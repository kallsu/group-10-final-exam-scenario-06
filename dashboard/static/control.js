/* Presentation only. Every write uses the authorized backend tick boundary. */
(() => {
  'use strict';
  const el = id => document.getElementById(id);
  let decision = null, generation = 0, identityGeneration = 0, busy = false, pollTimer = null;
  let credentialValue = el('credential').value;
  const requests = new Set();
  function stopPolling() { clearTimeout(pollTimer); pollTimer = null; }
  const text = (parent, tag, value) => {
    const node = document.createElement(tag); node.textContent = value; parent.append(node); return node;
  };
  function metadata(parent, values) {
    const list = document.createElement('dl'); list.className = 'metadata'; parent.append(list);
    for (const [label, value] of Object.entries(values)) {
      const row = document.createElement('div'); list.append(row);
      text(row, 'dt', label); text(row, 'dd', value == null ? 'Not supplied' : String(value));
    }
  }
  function showError(id, message) { el(id).textContent = message || ''; el(id).hidden = !message; }
  async function api(path, method = 'GET', payload) {
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 7000);
    requests.add(controller);
    try {
      const headers = {Accept: 'application/json'};
      if (!path.startsWith('history')) headers.Authorization = 'Bearer ' + el('credential').value;
      if (payload !== undefined) headers['Content-Type'] = 'application/json';
      const response = await fetch('/control/api/' + path, {method, headers, signal: controller.signal,
        cache: 'no-store', body: payload === undefined ? undefined : JSON.stringify(payload)});
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.error === 'string' ? data.error : 'Control request failed.');
      return data;
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('Request timed out. Inspect history before retrying a send.');
      if (error instanceof TypeError) throw new Error('Service could not be reached. Inspect history before retrying a send.');
      throw error;
    } finally { clearTimeout(timeout); requests.delete(controller); }
  }
  function newWindow() {
    el('tick').value = 'ui-' + crypto.randomUUID();
    el('utc-time').value = new Date().toISOString().slice(0,19);
  }
  function report(parent, row, commandId) {
    metadata(parent, {'Report status': row.report_status, 'Report count': row.report_count});
    const actual = row.report;
    if (!actual) { text(parent, 'p', 'No device report received. State and effect remain unconfirmed.'); return false; }
    if (actual.command_event_id !== commandId || (row.command && actual.command !== row.command)
        || row.report_status === 'mismatch') {
      text(parent, 'p', 'Report correlation mismatch. Device effect is not confirmed for this command.'); return true;
    }
    metadata(parent, {'State report ID': actual.event_id, 'Answers command ID': actual.command_event_id,
      'Device result': actual.status, 'Reported state': actual.reported_state,
      'Reported at (UTC)': actual.reported_at, 'Device reason': actual.reason});
    text(parent, 'h4', 'Simulated effect from device report');
    text(parent, 'p', actual.effect ? `${actual.effect.field}: ${actual.effect.value} ${actual.effect.unit}` : 'No effect reported.');
    text(parent, 'h4', 'Reported actuator snapshot');
    metadata(parent, actual.actuators || {});
    return true;
  }
  function renderDecision() {
    el('results').replaceChildren();
    metadata(el('results'), {'Run ID': decision.run_id, 'Decision window': decision.tick_id});
    if (!decision.devices.length) text(el('results'), 'p', 'No command candidates for this window.');
    for (const device of decision.devices) {
      const card = document.createElement('article'); el('results').append(card);
      text(card, 'h3', device.device_id);
      for (const candidate of device.candidates) {
        const item = document.createElement('div'); item.className = 'candidate' + (candidate.selected ? ' selected' : '');
        card.append(item); text(item, 'h4', candidate.command);
        metadata(item, {'Command ID': candidate.command_event_id, Source: candidate.source,
          'Candidate reason': candidate.reason, Decision: candidate.selected ? 'Selected' : 'Not selected — not dispatched',
          'Dispatch status': candidate.selected ? candidate.dispatch_status : 'Not dispatched'});
        const winner = device.selected_commands.find(row => row.command === candidate.command);
        if (winner) text(item, 'p', 'Selection reason: ' + winner.reason);
        if (candidate.result) report(item, candidate.result, candidate.command_event_id);
        else if (candidate.selected) text(item, 'p', 'Awaiting device report; broker acknowledgement is not device confirmation.');
      }
    }
  }
  async function refreshReports(version) {
    if (!decision || version !== generation) return false;
    const current = decision;
    let waiting = false;
    // Query each selected command through the authorized per-device read path.
    for (const device of current.devices) for (const candidate of device.candidates.filter(row => row.selected)) {
      const result = await api(`devices/${device.device_id}/commands/${encodeURIComponent(candidate.command_event_id)}`);
      if (version !== generation) return false;
      if (result.run_id !== current.run_id) throw new Error('Report run differs from the selected decision.');
      candidate.result = result;
      waiting ||= !result.report;
    }
    showError('control-error', ''); renderDecision(); return waiting;
  }
  async function poll(version, deadline) {
    if (version !== generation) return;
    try {
      const waiting = await refreshReports(version);
      if (version !== generation) return;
      if (waiting && Date.now() < deadline) {
        pollTimer = setTimeout(() => { pollTimer = null; poll(version, deadline); }, 1000); return;
      }
      el('control-status').textContent = waiting
        ? 'Report wait timed out. The device result is still unknown. Refresh reports or inspect history; do not resend automatically.'
        : 'Device report retrieval finished. Check each device result below.';
    } catch (error) {
      if (version === generation) {
        for (const device of decision.devices) for (const candidate of device.candidates) delete candidate.result;
        renderDecision(); showError('control-error', error.message);
      }
    }
  }
  el('control-form').addEventListener('submit', async event => {
    event.preventDefault(); if (busy) return;
    busy = true; generation++; stopPolling(); const version = generation;
    showError('control-error', ''); el('control-status').textContent = 'Contacting control service…';
    const action = event.submitter.value, tick = el('tick').value;
    const form = el('control-form'); form.setAttribute('aria-busy', 'true');
    form.querySelectorAll('button').forEach(button => { button.disabled = true; });
    el('refresh-reports').disabled = true;
    try {
      if (action === 'open') {
        decision = null; el('results').replaceChildren();
        const observation = {};
        for (const [id, field] of [['temperature','room_temperature'],['humidity','room_humidity'],['power','electricity_consumption']]) {
          if (el(id).value !== '') observation[field] = Number(el(id).value);
        }
        if (el('motion').value !== '') observation.motion_status = el('motion').value === 'true';
        const target = el('target').value;
        const devices = target.startsWith('devices/') ? [target.split('/')[1]] : ['SITE-01','SITE-02'];
        const payload = {tick_id: tick, utc_time: el('utc-time').value + 'Z',
          readings: Object.fromEntries(devices.map(device => [device, observation]))};
        if (el('vacancy').value !== '') payload.vacancy_seconds = Number(el('vacancy').value);
        await api('groups/GROUP-01/ticks', 'POST', payload);
        if (version !== generation) return;
        el('control-status').textContent = 'Decision window opened. Queue intended commands before resolving.';
      } else if (action === 'queue') {
        await api(el('target').value + '/commands', 'POST', {command: el('command').value, tick_id: tick});
        if (version !== generation) return;
        el('control-status').textContent = 'Command accepted for collection. It has not been dispatched.';
      } else {
        decision = null; el('results').replaceChildren();
        const result = await api(`groups/GROUP-01/ticks/${encodeURIComponent(tick)}/finalize`, 'POST');
        if (version !== generation) return;
        decision = result; renderDecision();
        el('control-status').textContent = 'Decision resolved. Waiting for separate device reports…';
        el('history-run').value = result.run_id;
        poll(version, Date.now() + 10000);
      }
    } catch (error) {
      if (version === generation) { el('control-status').textContent = ''; showError('control-error', error.message); }
    }
    finally {
      if (version === generation) {
        busy = false; form.removeAttribute('aria-busy');
        form.querySelectorAll('button').forEach(button => { button.disabled = false; });
        el('refresh-reports').disabled = !decision;
      }
    }
  });
  el('new-window').addEventListener('click', () => {
    generation++; stopPolling(); decision = null; newWindow(); el('results').replaceChildren();
    el('refresh-reports').disabled = true; showError('control-error','');
    el('control-status').textContent = 'New window ID prepared. Existing backend history is retained.';
  });
  el('refresh-reports').addEventListener('click', () => { generation++; stopPolling(); poll(generation, Date.now() + 10000); });
  el('history-form').addEventListener('submit', async event => {
    event.preventDefault(); const form = event.currentTarget;
    if (form.getAttribute('aria-busy')) return;
    const identity = identityGeneration;
    form.setAttribute('aria-busy', 'true'); form.querySelector('button').disabled = true;
    showError('history-error',''); el('history').replaceChildren();
    el('history-status').textContent = 'Retrieving command history…';
    try {
      const params = new URLSearchParams({run_id: el('history-run').value,
        device_id: el('history-device').value, command_event_id: el('history-command').value});
      const data = await api('history?' + params);
      if (identity !== identityGeneration) return;
      el('history-status').textContent = `${data.commands.length} backend command records (up to 100).`;
      if (!data.commands.length) text(el('history'), 'p', 'No matching command history.');
      for (const row of data.commands) {
        const card = document.createElement('article'); el('history').append(card);
        text(card, 'h3', `${row.device_id} · ${row.command}`);
        const meta = row.metadata || {}, automation = meta.automation || {};
        metadata(card, {'Run ID': row.run_id, 'Command ID': row.command_event_id, 'Recorded at (UTC)': row.recorded_at,
          Source: meta.source, 'Decision window': automation.tick_id,
          Decision: meta.selected === true ? 'Selected' : meta.selected === false ? 'Not selected — not dispatched' : 'Not supplied',
          'Winning command': automation.selected_command, 'Selection reason': automation.selection_reason});
        text(card, 'p', 'Same-window candidates: ' + (automation.candidate_commands || []).join(' / '));
        if (meta.selected === false) text(card, 'p', 'This candidate was not dispatched; no effect is expected for it.');
        else report(card, {...row, report: row.latest_report}, row.command_event_id);
      }
    } catch (error) {
      if (identity === identityGeneration) {
        el('history').replaceChildren(); el('history-status').textContent = ''; showError('history-error', error.message);
      }
    }
    finally {
      if (identity === identityGeneration) { form.removeAttribute('aria-busy'); form.querySelector('button').disabled = false; }
    }
  });
  function resetIdentity() {
    identityGeneration++; generation++; stopPolling();
    for (const controller of requests) controller.abort();
    requests.clear(); decision = null; busy = false;
    el('results').replaceChildren(); el('history').replaceChildren();
    el('control-status').textContent = ''; el('history-status').textContent = '';
    showError('control-error', ''); showError('history-error', '');
    for (const id of ['control-form', 'history-form']) {
      el(id).removeAttribute('aria-busy');
      el(id).querySelectorAll('button').forEach(button => { button.disabled = false; });
    }
    el('refresh-reports').disabled = true;
    newWindow();
  }
  for (const event of ['input', 'change']) el('credential').addEventListener(event, () => {
    if (credentialValue === el('credential').value) return;
    credentialValue = el('credential').value; resetIdentity();
  });
  // Credentials are never placed in URLs, browser storage, HTML attributes or history.
  window.addEventListener('pagehide', () => { el('credential').value = ''; credentialValue = ''; resetIdentity(); });
  newWindow();
})();
