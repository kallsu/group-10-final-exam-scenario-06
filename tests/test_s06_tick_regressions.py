"""Regression coverage for cross-request arbitration and legacy-route bypass."""
from concurrent.futures import ThreadPoolExecutor
import json
import unittest
from unittest.mock import Mock
from uuid import uuid4
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_s06_automation import Identity, Repository, Publisher, ACTOR
from app.routes.s06_control_routes import S06ControlRoutes
from app.services.s06_control_service import S06ControlError, S06ControlService
from s06_simulator.device import DeviceSimulator
from s06_simulator.transport import topic


class TickRegressionTests(unittest.TestCase):
    def setup_controller(self):
        repository, publisher = Repository(), Publisher()
        service = S06ControlService(Identity(), repository, repository, publisher,
            run_id='regression', group_actor_allowlist={'GROUP-01': frozenset({ACTOR})})
        app = FastAPI()
        app.include_router(S06ControlRoutes(service).router)
        return TestClient(app), repository, publisher

    def test_both_arrival_orders_across_tick_and_manual_routes(self):
        headers = {'Authorization': 'Bearer authorized'}
        base = '/api/v1/s06/control/groups/GROUP-01'
        for manual_first in (False, True):
            for manual_route in (base + '/commands', '/api/v1/s06/control/devices/SITE-01/commands', base + '/ticks'):
                with self.subTest(manual_first=manual_first, route=manual_route):
                    client, repository, publisher = self.setup_controller()
                    empty = {'tick_id': 'same', 'utc_time': '2026-12-12T12:00:00Z', 'readings': {'SITE-01': {}}}
                    self.assertEqual(client.post(base + '/ticks', headers=headers, json=empty).status_code, 202)
                    safety = dict(empty, readings={'SITE-01': {'electricity_consumption': 1200}})
                    manual = (dict(empty, manual_command='switch non-essential load on')
                              if manual_route.endswith('/ticks') else
                              {'tick_id': 'same', 'command': 'switch non-essential load on'})
                    arrivals = [(base + '/ticks', safety), (manual_route, manual)]
                    if manual_first:
                        arrivals.reverse()
                    for route, body in arrivals:
                        self.assertEqual(client.post(route, headers=headers, json=body).status_code, 202)
                    # Retries during collection must not duplicate candidates.
                    for route, body in arrivals:
                        self.assertEqual(client.post(route, headers=headers, json=body).status_code, 202)
                    self.assertEqual(publisher.published, [])
                    result = client.post(base + '/ticks/same/finalize', headers=headers)
                    self.assertEqual(result.status_code, 202)
                    site1 = [p for p in publisher.published if p['device_id'] == 'SITE-01']
                    self.assertEqual([p['command'] for p in site1], ['switch non-essential load off'])
                    device = DeviceSimulator('regression')
                    for payload in site1:
                        device.handle(topic('regression', 'command', 'SITE-01'), json.dumps(payload).encode())
                    self.assertEqual(device.states['SITE-01']['smart_power_switch'], 'off')
                    rows = [r for r in repository.commands if r['payload']['device_id'] == 'SITE-01']
                    self.assertEqual({r['payload']['command'] for r in rows},
                        {'switch non-essential load off', 'switch non-essential load on'})
                    before = len(publisher.published)
                    self.assertEqual(client.post(base + '/ticks/same/finalize', headers=headers).json(), result.json())
                    self.assertEqual(len(publisher.published), before)
                    self.assertEqual(client.post(manual_route, headers=headers, json=manual).status_code, 409)

    def test_concurrent_finalize_publishes_once(self):
        client, repository, publisher = self.setup_controller()
        headers = {'Authorization': 'Bearer authorized'}
        base = '/api/v1/s06/control/groups/GROUP-01/ticks'
        client.post(base, headers=headers, json={'tick_id': 'tick', 'utc_time': '2026-12-12T12:00:00Z',
                    'readings': {'SITE-01': {'room_temperature': 31}}})
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda _: client.post(base + '/tick/finalize', headers=headers), range(4)))
        self.assertTrue(all(result.status_code == 202 for result in results))
        self.assertEqual(len(publisher.published), 1)
        self.assertEqual(len(repository.commands), 1)

    def test_denied_finalize_has_no_side_effects(self):
        client, repository, publisher = self.setup_controller()
        response = client.post('/api/v1/s06/control/groups/GROUP-01/ticks/absent/finalize')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(repository.commands, [])
        self.assertEqual(publisher.published, [])

    def test_group_manual_targets_also_receive_schedule_safety(self):
        client, repository, publisher = self.setup_controller()
        headers = {'Authorization': 'Bearer authorized'}
        base = '/api/v1/s06/control/groups/GROUP-01'
        client.post(base + '/ticks', headers=headers, json={
            'tick_id': 'after-hours', 'utc_time': '2026-12-12T17:30:00Z',
            'readings': {'SITE-01': {}}})
        client.post(base + '/commands', headers=headers, json={
            'tick_id': 'after-hours', 'command': 'switch non-essential load on'})
        response = client.post(base + '/ticks/after-hours/finalize', headers=headers)
        self.assertEqual(response.status_code, 202)
        self.assertEqual({p['device_id'] for p in publisher.published}, {'SITE-01', 'SITE-02'})
        self.assertTrue(all(p['command'] == 'switch non-essential load off' for p in publisher.published))
        self.assertEqual(len(repository.commands), 4)
        for name in ('switch non-essential load on', 'switch non-essential load off'):
            ids = {r['payload']['event_id'] for r in repository.commands if r['payload']['command'] == name}
            self.assertEqual(len(ids), 1)
        command_id = publisher.published[0]['event_id']
        for payload in publisher.published:
            _, report = DeviceSimulator('regression').handle(
                topic('regression', 'command', payload['device_id']), json.dumps(payload).encode())
            repository.reports[(payload['device_id'], command_id)] = report
        result = client.get(base + '/commands/' + command_id, headers=headers)
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.json()['complete'])

    def test_owner_and_timestamp_are_enforced_before_mutation(self):
        identity = Mock()
        owner, other = uuid4(), uuid4()
        identity.resolve_actor.side_effect = lambda headers: Mock(actor_id=owner if headers == ['owner'] else other)
        repository, publisher = Repository(), Publisher()
        service = S06ControlService(identity, repository, repository, publisher,
            run_id='ownership', group_actor_allowlist={'GROUP-01': frozenset({owner, other})})
        request = {'tick_id': 'tick', 'utc_time': '2026-12-12T12:00:00Z',
                   'readings': {'SITE-01': {'room_temperature': 31}}}
        service.run_automation_tick(['owner'], 'GROUP-01', request)
        for operation in (
            lambda: service.run_automation_tick(['other'], 'GROUP-01', request),
            lambda: service.command_device(['other'], 'SITE-01', {'tick_id': 'tick', 'command': 'cool'}),
            lambda: service.finalize_tick(['other'], 'GROUP-01', 'tick'),
        ):
            with self.assertRaises(S06ControlError) as error:
                operation()
            self.assertEqual(error.exception.status, 403)
        with self.assertRaises(S06ControlError) as error:
            service.run_automation_tick(['owner'], 'GROUP-01', dict(request, utc_time='2026-12-12T13:00:00Z'))
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(repository.commands, [])
        self.assertEqual(publisher.published, [])
        service.finalize_tick(['owner'], 'GROUP-01', 'tick')
        self.assertEqual(len(repository.commands), 1)

    def test_write_failure_closes_tick_without_publication_or_retry(self):
        repository, publisher = Repository(), Publisher()
        service = S06ControlService(Identity(), repository, repository, publisher,
            run_id='failure', group_actor_allowlist={'GROUP-01': frozenset({ACTOR})})
        service.run_automation_tick(['Bearer authorized'], 'GROUP-01', {
            'tick_id': 'failed', 'utc_time': '2026-12-12T12:00:00Z',
            'readings': {'SITE-01': {'room_temperature': 31}}})
        repository.record_command = Mock(side_effect=RuntimeError('private SQL details'))
        for expected in (503, 409):
            with self.assertRaises(S06ControlError) as error:
                service.finalize_tick(['Bearer authorized'], 'GROUP-01', 'failed')
            self.assertEqual(error.exception.status, expected)
            self.assertNotIn('private SQL', str(error.exception))
        self.assertEqual(repository.record_command.call_count, 1)
        self.assertEqual(publisher.published, [])
