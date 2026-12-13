"""PR 18 coordinator routing and human-only timing guards; no live fixtures."""
import threading
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from tools.pr18_live import measurements_page, tick


class LiveCoordinatorTests(unittest.TestCase):
    def test_single_device_request_does_not_expand_to_the_group(self):
        with patch('tools.pr18_live.api',return_value={}) as call:
            tick(Mock(),{'SITE-01':{'room_temperature':31}},'cool')
        self.assertEqual(call.call_args_list[1].args[2],'devices/SITE-01/commands')
        self.assertNotIn('groups/GROUP-01/commands',[row.args[2] for row in call.call_args_list])

    def test_group_request_uses_existing_group_endpoint(self):
        with patch('tools.pr18_live.api',return_value={}) as call:
            tick(Mock(),{'SITE-01':{},'SITE-02':{}},'cool')
        self.assertEqual(call.call_args_list[1].args[2],'groups/GROUP-01/commands')

    def test_c30_has_no_measurement_until_explicit_correct_operator_submission(self):
        app=FastAPI(); finished=threading.Event(); observations={}
        measurements_page(app,[{'metadata':{'selected':True},'latest_report':{'reported_state':'off'}}],
                          finished,observations)
        with TestClient(app,raise_server_exceptions=False) as client:
            page=client.get('/pr18/c30')
            self.assertEqual(page.status_code,200)
            self.assertEqual(observations,{})
            self.assertFalse(finished.is_set())
            incorrect={'operator':'synthetic unit fixture','mode':'baseline','seconds':1.2,
                       'winner':'manual_on','state':'on','same_operator':True}
            self.assertGreaterEqual(client.post('/pr18/c30/observation',json=incorrect).status_code,400)
            self.assertEqual(observations,{})
            self.assertFalse(finished.is_set())


if __name__=='__main__': unittest.main()
