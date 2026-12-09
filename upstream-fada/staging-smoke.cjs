const assert = require('node:assert/strict');
const { randomUUID } = require('node:crypto');
const { chromium } = require(process.env.FADA_PLAYWRIGHT || 'playwright');

const base = 'http://127.0.0.1:14701';
const token = process.env.FADA_CLEAN_TOKEN;

async function call(socket, method, params) {
  const id = randomUUID();
  return new Promise((resolve, reject) => {
    function finish() {
      clearTimeout(timeout);
      socket.removeEventListener('message', onMessage);
    }
    function onMessage(event) {
      const frame = JSON.parse(event.data);
      if (frame.type !== 'res' || frame.id !== id) return;
      finish();
      if (frame.ok) resolve(frame.payload);
      else reject(new Error(method + ' failed: ' + frame.error?.message));
    }
    const timeout = setTimeout(() => {
      finish();
      reject(new Error(method + ' timed out'));
    }, 5000);
    socket.addEventListener('message', onMessage);
    socket.send(JSON.stringify({ type: 'req', id, method, params }));
  });
}

async function testBoard(page) {
  const socket = new WebSocket('ws://127.0.0.1:14701/ws');
  const headers = { Authorization: 'Bearer ' + token, 'X-GoClaw-User-Id': 'system' };
  const suffix = randomUUID().slice(0, 8);
  const teamName = 'Fada staging ' + suffix;
  const subject = 'Native task ' + suffix;
  const agents = [];
  let team;
  try {
    await new Promise((resolve, reject) => {
      socket.addEventListener('open', resolve, { once: true });
      socket.addEventListener('error', reject, { once: true });
    });
    await call(socket, 'connect', { token, user_id: 'system', protocolVersion: 3 });
    for (const role of ['lead', 'member']) {
      const agentKey = 'fada-test-' + role + '-' + suffix;
      const response = await page.request.post(base + '/v1/agents', {
        headers,
        data: { agent_key: agentKey, display_name: agentKey, agent_type: 'predefined', summon: false },
      });
      assert.ok(response.ok(), 'Create temporary agent HTTP ' + response.status());
      agents.push(await response.json());
    }
    ({ team } = await call(socket, 'teams.create', {
      name: teamName, lead: agents[0].id, members: [agents[1].id],
    }));
    const { task } = await call(socket, 'teams.tasks.create', { teamId: team.id, subject });
    assert.equal(task.status, 'pending');
    await page.reload();
    await page.getByRole('button', { name: teamName, exact: true }).click();
    await page.getByText(subject, { exact: true }).waitFor({ timeout: 10000 });
    console.log('PASS Fada shows a task written to the native GoClaw Teams API');
  } finally {
    try {
      if (team) await call(socket, 'teams.delete', { teamId: team.id });
    } finally {
      socket.close();
      for (const agent of agents) {
        const response = await page.request.delete(base + '/v1/agents/' + agent.id, { headers });
        assert.ok(response.ok(), 'Delete temporary agent HTTP ' + response.status());
      }
    }
  }
}

(async () => {
  assert.ok(token, 'Set FADA_CLEAN_TOKEN for the isolated local staging tunnel');
  const browser = await chromium.launch({ executablePath: process.env.FADA_TEST_BROWSER });
  try {
    const page = await browser.newPage({ locale: 'en-US' });
    await page.goto(base + '/login');
    await page.locator('#userId').fill('system');
    await page.locator('#token').fill(token);
    const validated = page.waitForResponse(response => response.url().endsWith('/v1/agents'));
    await page.locator('form button[type=submit]').click();
    assert.equal((await validated).status(), 200);
    await page.waitForURL('**/setup', { timeout: 20000 });
    await page.getByRole('combobox').first().click();
    await page.getByRole('option', { name: /openrouter/i }).waitFor();
    await page.getByRole('option', { name: 'Ollama (Local)', exact: true }).waitFor();
    console.log('PASS native GoClaw login and provider selector');

    await page.keyboard.press('Escape');
    page.once('dialog', dialog => dialog.accept());
    await page.getByText('Skip setup and go to dashboard', { exact: true }).click();
    await page.getByRole('link', { name: 'Công việc Fada' }).click();
    await page.getByRole('heading', { name: 'Công việc Fada' }).waitFor();
    await page.getByText('Chưa có đội GoClaw được cấp quyền.').waitFor();
    await page.getByRole('link', { name: 'Agent', exact: false }).first().waitFor();
    console.log('PASS Fada navigation inside GoClaw on an empty stack');
    await testBoard(page);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.message); process.exitCode = 1; });
