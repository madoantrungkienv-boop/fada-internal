const assert = require('node:assert/strict');
const { randomBytes, randomUUID } = require('node:crypto');
const base = 'http://127.0.0.1:14701';
const token = process.env.FADA_CLEAN_TOKEN;
assert.ok(token, 'Set FADA_CLEAN_TOKEN for the loopback staging tunnel');

async function rpc(socket, method, params) {
  const id = randomUUID();
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      socket.removeEventListener('message', onMessage);
      reject(new Error(method + ' timed out'));
    }, 7000);
    function onMessage(event) {
      const res = JSON.parse(event.data);
      if (res.type !== 'res' || res.id !== id) return;
      clearTimeout(timer);
      socket.removeEventListener('message', onMessage);
      if (res.ok) resolve(res.payload);
      else reject(new Error(method + ': ' + res.error?.message));
    }
    socket.addEventListener('message', onMessage);
    socket.send(JSON.stringify({ type: 'req', id, method, params }));
  });
}

async function request(path, key, status, method = 'GET', body, user = 'system', tenant) {
  const res = await fetch(base + path, {
    method,
    headers: {
      Authorization: 'Bearer ' + key,
      'X-GoClaw-User-Id': user,
      'Content-Type': 'application/json',
      ...(tenant ? { 'X-GoClaw-Tenant-Id': tenant } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const value = await res.json();
  assert.equal(res.status, status, method + ' ' + path + ': ' + (value.error?.message ?? value.error ?? ''));
  return value;
}

async function browserFlow(lead, member, subject) {
  const { chromium } = require(process.env.FADA_PLAYWRIGHT || 'playwright');
  const browser = await chromium.launch({ executablePath: process.env.FADA_TEST_BROWSER });
  async function login(account) {
    const page = await browser.newPage({ locale: 'en-US' });
    await page.goto(base + '/login');
    await page.locator('#userId').fill(account.user);
    await page.locator('#token').fill(account.key);
    const validation = page.waitForResponse(response => response.url().endsWith('/v1/agents'));
    await page.locator('form button[type=submit]').click();
    assert.equal((await validation).status(), 200);
    await page.waitForURL('**/setup', { timeout: 20000 });
    await page.getByRole('combobox').first().click();
    await page.getByRole('option', { name: /openrouter/i }).waitFor();
    await page.keyboard.press('Escape');
    page.once('dialog', dialog => dialog.accept());
    await page.getByText('Skip setup and go to dashboard', { exact: true }).click();
    await page.getByRole('link', { name: 'Công việc Fada' }).click();
    return page;
  }
  try {
    const manager = await login(lead);
    await manager.getByLabel('Tên công việc').fill(subject);
    await manager.getByLabel('Brief', { exact: true }).fill('Brief staging');
    await manager.getByLabel('Người phụ trách').selectOption(member.user);
    await manager.getByLabel('Hạn hoàn thành').fill('2027-01-01T15:00');
    await manager.getByRole('button', { name: 'Giao việc', exact: true }).click();
    await manager.getByText(subject, { exact: true }).waitFor();

    const employee = await login(member);
    await employee.getByRole('heading', { name: 'Việc của tôi' }).waitFor();
    await employee.getByText(subject, { exact: true }).click();
    await employee.getByRole('button', { name: 'Nhận việc', exact: true }).click();
    await employee.getByRole('button', { name: 'Kết nối model', exact: true }).waitFor();
    assert.equal(await employee.getByRole('button', { name: 'Chạy agent', exact: true }).isEnabled(), false);
    await employee.getByLabel('Kết quả công việc', { exact: true }).fill('Bản nộp thủ công');
    await employee.getByRole('button', { name: 'Nộp bài', exact: true }).click();
    await employee.getByText('Bản nộp thủ công', { exact: true }).waitFor();

    await manager.reload();
    await manager.getByText(subject, { exact: true }).click();
    await manager.getByText('Bản nộp thủ công', { exact: true }).waitFor();
    await manager.getByRole('button', { name: 'Duyệt', exact: true }).click();
    await manager.getByText(/^Đã duyệt ·/).waitFor();
    console.log('PASS native token login and provider selector, Lead and Member UI workflow without a model');
  } finally {
    await browser.close();
  }
}

async function main() {
  const socket = new WebSocket('ws://127.0.0.1:14701/ws');
  const users = [];
  const keys = [];
  let tenant;
  const root = '/v1/fada-work';
  try {
    await new Promise((resolve, reject) => {
      socket.addEventListener('open', resolve, { once: true });
      socket.addEventListener('error', reject, { once: true });
    });
    await rpc(socket, 'connect', { token, user_id: 'system', protocolVersion: 3 });
    const tenants = await request('/v1/tenants', token, 200);
    tenant = (tenants.tenants ?? tenants).find(item => item.slug === 'fada');
    if (!tenant) tenant = await rpc(socket, 'tenants.create', { name: 'Fada', slug: 'fada' });
    async function account(role) {
      const user = 'fada-' + randomBytes(12).toString('hex');
      await rpc(socket, 'tenants.users.add', { tenant_id: tenant.id, user_id: user, role });
      users.push(user);
      const key = await rpc(socket, 'api_keys.create', {
        name: 'Fada staging ' + user, owner_id: user, tenant_id: tenant.id, scopes: ['operator.write'], expires_in: 900,
      });
      keys.push(key.id);
      return { user, key: key.key };
    }
    const lead = await account('admin');
    const member = await account('member');
    const other = await account('member');
    const taskInput = {
      subject: 'Fada staging ' + randomUUID(), brief: 'Kiểm thử giao nhận, sửa và duyệt.',
      assignee: member.user, due_at: '2027-01-01T08:00:00Z',
    };
    assert.equal((await request(root, lead.key, 200)).lead, true);
    assert.equal((await request(root, member.key, 200, 'GET', undefined, lead.user)).lead, false);
    await request(root, member.key, 403, 'POST', taskInput);
    const item = await request(root, lead.key, 201, 'POST', taskInput);
    assert.equal(item.status, 'assigned');
    assert.equal((await request(root, member.key, 200)).items[0].id, item.id);
    assert.equal((await request(root, other.key, 200)).items.length, 0);
    await request(root + '/' + item.id, other.key, 404);
    const path = root + '/' + item.id;
    const perform = (key, status, action, revision, content = '') =>
      request(path, key, status, 'POST', { action, revision, content });
    const accepted = await perform(member.key, 200, 'accept', 1);
    assert.equal(accepted.status, 'in_progress');
    assert.equal((await request(root + '/model', member.key, 200)).connected, false);
    const memberAgent = await request('/v1/agents', token, 201, 'POST', {
      agent_key: 'task-fixture-' + randomBytes(4).toString('hex'),
      display_name: 'Task smoke agent', agent_type: 'predefined', summon: false,
    }, member.user, tenant.id);
    try {
      // The task flow remains usable with no configured provider.
      const result = await request(path + '/run', member.key, 409, 'POST', {
        agent: memberAgent.id, skill: '', model: 'gpt-4.1-mini', revision: 2,
      });
      assert.equal(result.error, 'connect_personal_model');
    } finally {
      await request('/v1/agents/' + memberAgent.id, token, 200, 'DELETE', undefined, 'system', tenant.id);
    }
    const first = await perform(member.key, 200, 'submit', 2, 'Kết quả bản một');
    assert.equal(first.status, 'submitted');
    await perform(member.key, 403, 'approve', 3);
    await perform(lead.key, 200, 'request_changes', 3, 'Bổ sung nguồn');
    await perform(member.key, 200, 'submit', 4, 'Kết quả bản hai');
    await perform(lead.key, 409, 'approve', 3);
    const final = await perform(lead.key, 200, 'approve', 5);
    assert.equal(final.status, 'approved');
    const detail = await request(path, lead.key, 200);
    assert.deepEqual(detail.events.map(item => item.action),
      ['approve', 'submit', 'request_changes', 'submit', 'accept', 'assign']);
    assert.equal(detail.events[1].content, 'Kết quả bản hai');
    assert.equal(detail.events[3].content, 'Kết quả bản một');
    console.log('PASS native scoped identity, Lead assignment and approval, Member manual submission, unrelated Member denied, stale approval rejected, history retained');

    // Save and revoke fake credentials without contacting a model provider.
    const connected = await request(root + '/model', member.key, 200, 'PUT', {
      kind: 'openai', credential: 'staging-placeholder-not-a-real-key',
    });
    assert.equal(connected.connected, true);
    assert.equal((await request(root + '/model', other.key, 200)).connected, false);
    await request(root + '/model', member.key, 200, 'DELETE');
    assert.equal((await request(root + '/model', member.key, 200)).connected, false);
    console.log('PASS person-scoped model connection state and revocation without model traffic');
    if (process.env.FADA_TEST_BROWSER) await browserFlow(lead, member, 'Browser staging ' + randomUUID());
  } finally {
    if (tenant) {
      await rpc(socket, 'connect', { token, user_id: 'system', tenant_id: tenant.id, protocolVersion: 3 });
      for (const id of keys) {
        await rpc(socket, 'api_keys.revoke', { id }).catch(() => console.error('Temporary key cleanup requires staging maintenance.'));
      }
      for (const user_id of users) {
        await rpc(socket, 'tenants.users.remove', { tenant_id: tenant.id, user_id }).catch(() => console.error('Temporary member cleanup requires staging maintenance.'));
      }
    }
    socket.close();
  }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
