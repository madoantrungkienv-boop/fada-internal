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

async function stagingPairing(owner, tenant, account, other, lead) {
  const memberSocket = new WebSocket('ws://127.0.0.1:14701/ws');
  const open = socket => new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, { once: true });
    socket.addEventListener('error', reject, { once: true });
  });
  const root = '/v1/fada-work';
  const headers = { 'X-GoClaw-User-Id': other.user, 'Content-Type': 'application/json' };
  const pending = await open(memberSocket).then(() =>
    rpc(memberSocket, 'connect', { user_id: account.user, protocolVersion: 3 }));
  assert.equal(pending.status, 'pending_pairing');

  await rpc(owner, 'connect', { token, user_id: 'system', tenant_id: tenant.id, protocolVersion: 3 });
  const { paired } = await rpc(owner, 'device.pair.approve', { code: pending.pairing_code });
  assert.notEqual(paired.sender_id, pending.sender_id);
  const status = await rpc(memberSocket, 'browser.pairing.status', { sender_id: pending.sender_id });
  assert.equal(status.status, 'approved');
  const session = await rpc(memberSocket, 'connect', {
    user_id: account.user, sender_id: pending.sender_id, protocolVersion: 3,
  });
  assert.equal(session.tenant_id, tenant.id);
  assert.equal(session.role, 'operator');

  async function pairedRequest(path, expected, method = 'GET', body, sender = pending.sender_id) {
    const res = await fetch(base + path, {
      method, headers: { ...headers, 'X-GoClaw-Sender-Id': sender },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const json = await res.json();
    assert.equal(res.status, expected, method + ' ' + path + ': ' + (json.error?.message ?? json.error ?? ''));
    return json;
  }
  let agent;
  try {
    await pairedRequest(root, 403, 'GET', undefined, paired.sender_id);
    assert.equal((await pairedRequest(root, 200)).lead, false);
    if (process.env.FADA_MULTI_PROVIDER === '1') {
      const catalog = await pairedRequest(root + '/model/providers', 200);
      assert.ok(catalog.length >= 10);
      assert.ok(catalog.every(provider => Object.keys(provider).sort().join(',') === 'kind,label'));
      const start = root + '/model/openrouter/start';
      const exchange = root + '/model/openrouter/exchange';
      await request(start, other.key, 403, 'POST', {});
      const flow = await pairedRequest(start, 200, 'POST', {});
      assert.match(flow.challenge, /^[A-Za-z0-9_-]{43}$/);
      await pairedRequest(exchange, 400, 'POST', { code: 'stage-code', state: 'wrong-state' });
      await pairedRequest(exchange, 200, 'POST', { code: 'stage-code', state: flow.state });
      await pairedRequest(exchange, 400, 'POST', { code: 'stage-code', state: flow.state });
      assert.equal((await pairedRequest(root + '/model', 200)).kind, 'openrouter');
    }
    const suffix = randomBytes(5).toString('hex');
    agent = await pairedRequest('/v1/agents', 201, 'POST', {
      agent_key: 'paired-fixture-' + suffix, display_name: 'Member native agent',
      agent_description: 'Return a short staging draft.', model: 'gpt-4.1-mini',
      provider: 'fada-task-personal', summon: false,
    });
    assert.equal(agent.owner_id, account.user);
    assert.equal(agent.provider, 'fada-task-personal');
    if (process.env.FADA_TEST_NATIVE_PERSONAL_CHAT === '1') {
      const chatRequest = { agentId: agent.agent_key, message: 'FADA_QA_CHAT_PROBE', stream: false };
      await assert.rejects(rpc(memberSocket, 'chat.send', chatRequest));
      await pairedRequest(root + '/model', 200, 'PUT', { kind: 'openai', credential: 'fada-local-simulator-fixture' });
      await pairedRequest(root + '/model', 200, 'PATCH', { model: 'gpt-4.1-mini' });
      const chat = await rpc(memberSocket, 'chat.send', chatRequest);
      assert.equal(chat.content, 'FADA_STAGE_DRAFT');
      await pairedRequest(root + '/model', 200, 'DELETE');
      await assert.rejects(rpc(memberSocket, 'chat.send', chatRequest));
      console.log('PASS native Chat uses a paired member credential and stops after disconnect');
    }

    if (process.env.FADA_TEST_SKILL_ZIP) {
      const file = require('node:fs').readFileSync(process.env.FADA_TEST_SKILL_ZIP);
      const body = new FormData();
      body.set('file', new Blob([file], { type: 'application/zip' }), 'skill.zip');
      const uploaded = await fetch(base + '/v1/skills/upload', {
        method: 'POST', headers: { 'X-GoClaw-Sender-Id': pending.sender_id, 'X-GoClaw-User-Id': other.user }, body,
      });
      const skill = await uploaded.json();
      assert.ok(uploaded.ok, 'Skill upload returned HTTP ' + uploaded.status);
      const available = await pairedRequest(root + '/skills?agent=' + agent.id, 200);
      assert.ok(available.some(item => item.id === skill.slug), 'Owned skill is available in the task picker');
      await request(root + '/skills?agent=' + agent.id, other.key, 404);
      if (process.env.FADA_MOCK_PROVIDER === '1') {
        const task = await request(root, lead.key, 201, 'POST', {
          subject: 'Staging AI handoff ' + randomUUID(), brief: 'FADA_STAGE_BRIEF',
          assignee: account.user, due_at: '2027-01-01T08:00:00Z',
        });
        const path = root + '/' + task.id;
        await pairedRequest(path, 200, 'POST', { action: 'accept', revision: 1 });
        await pairedRequest(root + '/model', 200, 'PUT', {
          kind: 'openai', credential: 'fada-local-simulator-fixture',
        });
        assert.deepEqual(await pairedRequest(root + '/model/catalog', 200), ['gpt-4.1-mini']);
        await pairedRequest(root + '/model', 502, 'PATCH', { model: 'unavailable-model' });
        assert.equal((await pairedRequest(root + '/model', 200)).model, '');
        await pairedRequest(root + '/model', 200, 'PATCH', { model: 'gpt-4.1-mini' });
        await pairedRequest(root + '/model', 200, 'PATCH', { agent_id: agent.id });
        const selected = await pairedRequest(root + '/model', 200);
        assert.equal(selected.model, 'gpt-4.1-mini');
        assert.equal(selected.agent_id, agent.id);
        assert.equal((await request(root + '/model', other.key, 200)).model, '');
        const input = { agent: agent.id, skill: skill.slug, revision: 2 };
        let draft = await pairedRequest(path + '/run', 200, 'POST', input);
        assert.equal(draft.content, 'FADA_STAGE_DRAFT');
        if (process.env.FADA_MULTI_PROVIDER === '1') {
          const oauth = await pairedRequest(root + '/model/openrouter/start', 200, 'POST', {});
          await pairedRequest(root + '/model/openrouter/exchange', 200, 'POST', { code: 'stage-code', state: oauth.state });
          const modelFixtures = [['openrouter', 'openai/stage-or'], ['gemini_native', 'gemini-stage'], ['anthropic_native', 'claude-stage']];
          if (process.env.FADA_PASSPORT_FLOW === '1') {
            modelFixtures.push(['moonshot', 'kimi-stage'], ['cohere', 'command-stage'], ['ollama_cloud', 'gemma-stage']);
          }
          for (const [kind, model] of modelFixtures) {
            try {
              if (kind !== 'openrouter') {
                await pairedRequest(root + '/model', 200, 'PUT', { kind, credential: 'fixture-' + kind });
              }
              assert.deepEqual(await pairedRequest(root + '/model/catalog', 200), [model]);
              await pairedRequest(root + '/model', 200, 'PATCH', { model });
              const status = await pairedRequest(root + '/model', 200);
              assert.equal(status.model, model);
              draft = await pairedRequest(path + '/run', 200, 'POST', input);
              assert.equal(draft.content, 'FADA_STAGE_DRAFT');
            } catch (error) {
              throw new Error(kind + ': ' + error.message);
            }
          }
          console.log('PASS OpenRouter account linking, Gemini and Anthropic adapters, per-provider catalog and Agent + Skill task');
        }
        await pairedRequest(root + '/model', 200, 'DELETE');
        await pairedRequest(path + '/run', 409, 'POST', input);
        await pairedRequest(path, 200, 'POST', { action: 'submit', revision: 2, content: draft.content });
        await request(path, lead.key, 200, 'POST', { action: 'approve', revision: 3 });
        console.log('PASS model catalog, rejected model leaves selection empty, verified model and Agent persist and run the paired Member task');
      }
    }

    await rpc(owner, 'device.pair.revoke', { senderId: paired.sender_id, channel: 'browser' });
    await pairedRequest(root, 403);
    await assert.rejects(rpc(memberSocket, 'status', {}));
    console.log('PASS native browser pairing, HTTP/WS identity binding, revocation and native Member resource creation');
    if (process.env.FADA_TEST_BROWSER) {
      const { chromium } = require(process.env.FADA_PLAYWRIGHT || 'playwright');
      const browser = await chromium.launch({ executablePath: process.env.FADA_TEST_BROWSER });
      try {
        const page = await browser.newPage({ locale: 'en-US' });
        await page.goto(base + '/login');
        await page.getByRole('button', { name: 'Pairing', exact: true }).click();
        await page.locator('#pairingUserId').fill(account.user);
        await page.getByRole('button', { name: 'Request Access' }).click();
        const codeLocator = page.locator('code').filter({ hasText: 'goclaw pairing approve' });
        await codeLocator.waitFor();
        const code = (await codeLocator.innerText()).trim().split(/\s+/).at(-1);
        const approved = await rpc(owner, 'device.pair.approve', { code });
        await page.waitForURL('**/setup', { timeout: 20000 });
        await page.getByRole('heading', { name: 'Kết nối AI cá nhân' }).waitFor();
        if (process.env.FADA_MOCK_PROVIDER === '1') {
          if (process.env.FADA_MULTI_PROVIDER === '1') {
            await page.getByRole('option', { name: 'Google Gemini', exact: true }).waitFor({ state: 'attached' });
            await page.getByRole('option', { name: 'Anthropic (Claude)', exact: true }).waitFor({ state: 'attached' });
            await page.route('https://openrouter.ai/auth?*', async route => {
              const authURL = new URL(route.request().url());
              const callback = new URL(authURL.searchParams.get('callback_url'));
              assert.equal(authURL.searchParams.get('code_challenge_method'), 'S256');
              callback.searchParams.set('state', authURL.searchParams.get('state'));
              callback.searchParams.set('code', 'stage-code');
              await route.fulfill({ status: 302, headers: { location: callback.href } });
            });
            await page.getByRole('button', { name: 'Kết nối tài khoản OpenRouter', exact: true }).click();
            await page.getByRole('heading', { name: 'Chọn model', exact: true }).waitFor();
            assert.equal(new URL(page.url()).searchParams.has('code'), false);
            await page.getByRole('button', { name: 'Quay lại', exact: true }).click();
            await page.getByLabel('Nhà cung cấp API').selectOption('openai');
          }
          await page.getByLabel('API key', { exact: true }).fill('fada-local-simulator-fixture');
          await page.getByRole('button', { name: 'Lưu kết nối', exact: true }).click();
          await page.getByRole('heading', { name: 'Chọn model', exact: true }).waitFor();
          await page.getByPlaceholder('Nhập hoặc chọn model').fill('gpt-4.1-mini');
          await page.keyboard.press('Escape');
          const verification = page.waitForResponse(response =>
            response.url().endsWith('/v1/fada-work/model') && response.request().method() === 'PATCH');
          await page.getByRole('button', { name: 'Kiểm tra và lưu model', exact: true }).click();
          const verified = await verification;
          assert.equal(verified.status(), 200, await verified.text());
          await page.getByRole('heading', { name: 'Chọn Agent GoClaw' }).waitFor();
          await page.getByLabel('Agent mặc định').selectOption(agent.id);
          await page.getByRole('button', { name: 'Lưu và vào Công việc Fada', exact: true }).click();
          console.log('PASS browser completed Provider, verified Model and saved Agent');
        } else {
          await page.getByRole('button', { name: 'Vào Công việc Fada', exact: true }).click();
        }
        await page.getByRole('heading', { name: 'Việc của tôi' }).waitFor();
        if (process.env.FADA_MOCK_PROVIDER === '1') {
          const subject = 'Setup defaults ' + randomUUID();
          await request(root, lead.key, 201, 'POST', {
            subject, brief: 'Check persisted AI preferences', assignee: account.user, due_at: '2027-01-01T08:00:00Z',
          });
          await page.reload();
          await page.getByText(subject, { exact: true }).click();
          await page.getByRole('button', { name: 'Nhận việc', exact: true }).click();
          await page.getByRole('button', { name: 'Chạy agent', exact: true })
            .and(page.locator('button:enabled')).waitFor();
          assert.equal(await page.getByLabel('Agent GoClaw').inputValue(), agent.id);
          assert.equal(await page.getByLabel('Tên model', { exact: true }).inputValue(), 'gpt-4.1-mini');
          if (process.env.FADA_PASSPORT_FLOW === '1') {
            const draft = page.getByLabel('Kết quả công việc', { exact: true });
            await draft.fill('Bản nháp đang viết');
            await page.getByRole('button', { name: 'Đổi kết nối model', exact: true }).click();
            await page.getByRole('link', { name: 'Mở kết nối OpenRouter ở tab mới' }).waitFor();
            await page.getByLabel('Nhà cung cấp API').selectOption('moonshot');
            await page.getByLabel('API key', { exact: true }).fill('fixture-moonshot');
            await page.getByRole('button', { name: 'Lưu kết nối', exact: true }).click();
            await page.getByPlaceholder('Nhập hoặc chọn model').fill('kimi-stage');
            await page.keyboard.press('Escape');
            await page.getByRole('button', { name: 'Kiểm tra và lưu model', exact: true }).click();
            await page.getByLabel('Agent mặc định').selectOption(agent.id);
            await page.getByRole('button', { name: 'Lưu và quay lại task', exact: true }).click();
            await page.getByRole('button', { name: 'Chạy agent', exact: true }).and(page.locator('button:enabled')).waitFor();
            assert.equal(await draft.inputValue(), 'Bản nháp đang viết');
            assert.equal(await page.getByLabel('Tên model', { exact: true }).inputValue(), 'kimi-stage');
            console.log('PASS native provider setup inside task retains the draft and activates the new model');
          }
          console.log('PASS native task editor prefilled the verified model and default Agent');
        }
        await rpc(owner, 'device.pair.revoke', { senderId: approved.paired.sender_id, channel: 'browser' });
        console.log('PASS Member signs in with native Pairing UI and enters Fada work in the same session');
      } finally {
        await browser.close();
      }
    }

  } finally {
    if (agent) await request('/v1/agents/' + agent.id, token, 200, 'DELETE', undefined, 'system', tenant.id);
    memberSocket.close();
  }
}

async function accountsFlow(socket, tenant, lead, member, owner) {
  const accounts = '/v1/fada-work/accounts';
  assert.equal((await request(accounts, lead.key, 200)).can_manage, false);
  await request(accounts, member.key, 403);
  await request(accounts, member.key, 403, 'POST', { display_name: 'unavailable', role: 'admin' });
  assert.equal((await request(accounts, owner.key, 200)).can_manage, false);
  await request(accounts + '/' + owner.user, lead.key, 404, 'DELETE');

  const browser = new WebSocket('ws://127.0.0.1:14701/ws');
  await new Promise((resolve, reject) => {
    browser.addEventListener('open', resolve, { once: true });
    browser.addEventListener('error', reject, { once: true });
  });
  const pending = await rpc(browser, 'connect', { user_id: owner.user, protocolVersion: 3 });
  await rpc(socket, 'connect', { token, user_id: 'system', tenant_id: tenant.id, protocolVersion: 3 });
  const { paired } = await rpc(socket, 'device.pair.approve', { code: pending.pairing_code });
  let created;
  let memberBrowser;
  async function browserRequest(path, code, method = 'GET', body, proof = '') {
    const res = await fetch(base + path, {
      method, headers: { 'X-GoClaw-Sender-Id': proof, 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await res.json();
    assert.equal(res.status, code, method + ' ' + path + ': ' + (data.error ?? ''));
    return data;
  }
  const ownerRequest = (path, code, method, body) => browserRequest(path, code, method, body, pending.sender_id);
  try {
    assert.equal((await ownerRequest('/v1/fada-work', 200)).manage_accounts, true);
    await ownerRequest(accounts, 400, 'POST', { display_name: 'Forbidden owner', role: 'owner' });
    created = await ownerRequest(accounts, 201, 'POST', { display_name: 'Staging account', role: 'member' });
    await ownerRequest(accounts + '/' + created.user_id, 400, 'PATCH', { role: 'owner' });
    await ownerRequest(accounts + '/' + created.user_id, 200, 'PATCH', { role: 'admin' });
    assert.equal((await ownerRequest(accounts, 200)).accounts.find(a => a.user_id === created.user_id).role, 'admin');
    await ownerRequest(accounts + '/' + created.user_id, 200, 'PATCH', { role: 'member' });

    memberBrowser = new WebSocket('ws://127.0.0.1:14701/ws');
    await new Promise((resolve, reject) => {
      memberBrowser.addEventListener('open', resolve, { once: true });
      memberBrowser.addEventListener('error', reject, { once: true });
    });
    const pair = await rpc(memberBrowser, 'connect', { user_id: created.user_id, protocolVersion: 3 });
    assert.ok((await ownerRequest(accounts, 200)).pending.includes(created.user_id));
    await ownerRequest(accounts + '/pairing', 404, 'POST', { user_id: member.user, code: pair.pairing_code });
    await ownerRequest(accounts + '/pairing', 200, 'POST', { user_id: created.user_id, code: pair.pairing_code });
    assert.equal((await rpc(memberBrowser, 'browser.pairing.status', { sender_id: pair.sender_id })).status, 'approved');
    const login = await rpc(memberBrowser, 'connect', {
      sender_id: pair.sender_id, user_id: created.user_id, protocolVersion: 3,
    });
    assert.equal(login.user_id, created.user_id);
    assert.equal(login.role, 'operator');
    const profile = '/v1/fada-work/profile';
    const session = '/v1/fada-work/password/session';
    const username = 'stage-' + created.user_id;
    const password = 'Stage-' + randomUUID();
    const newPassword = 'Stage-' + randomUUID();
    const patch = { display_name: 'Stage updated profile', username, new_password: password };
    await browserRequest(profile, 200, 'PATCH', patch, pair.sender_id);
    const get = await browserRequest(profile, 200, 'GET', undefined, pair.sender_id);
    assert.deepEqual(get, { display_name: patch.display_name, has_password: true, user_id: created.user_id, username });
    await ownerRequest(profile, 409, 'PATCH', patch);
    await request(profile, member.key, 403, 'PATCH', patch);
    const signedIn = await browserRequest(session, 200, 'POST', { username: username.toUpperCase(), password });
    const wsLogin = await rpc(memberBrowser, 'connect', { sender_id: signedIn.sender_id, user_id: created.user_id, protocolVersion: 3 });
    assert.equal(wsLogin.user_id, created.user_id);
    assert.equal((await browserRequest('/v1/fada-work', 200, 'GET', undefined, signedIn.sender_id)).lead, false);
    await browserRequest(profile, 403, 'PATCH', { ...patch, new_password: newPassword }, pair.sender_id);
    await browserRequest(profile, 200, 'PATCH', { ...patch, current_password: password, new_password: newPassword }, pair.sender_id);
    await browserRequest(profile, 403, 'GET', undefined, signedIn.sender_id);
    await browserRequest(session, 401, 'POST', { username, password });
    const current = await browserRequest(session, 200, 'POST', { username, password: newPassword });
    await rpc(memberBrowser, 'connect', { sender_id: current.sender_id, user_id: created.user_id, protocolVersion: 3 });
    await rpc(memberBrowser, 'agents.list', {});
    if (process.env.FADA_TEST_BROWSER) {
      const { chromium } = require(process.env.FADA_PLAYWRIGHT || 'playwright');
      const profileBrowser = await chromium.launch({ executablePath: process.env.FADA_TEST_BROWSER });
      try {
        const page = await profileBrowser.newPage({ locale: 'en-US' });
        await page.goto(base + '/login');
        await page.getByRole('button', { name: 'Mật khẩu', exact: true }).click();
        await page.getByLabel('Tên đăng nhập').fill(username);
        await page.getByLabel('Mật khẩu', { exact: true }).fill(newPassword);
        await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
        await page.getByRole('heading', { name: 'Kết nối AI cá nhân' }).waitFor();
        await page.getByRole('button', { name: 'Vào Công việc Fada', exact: true }).click();
        await page.locator('button[title="' + created.user_id + '"]').click();
        await page.getByRole('button', { name: 'Tài khoản của tôi' }).click();
        await page.getByRole('heading', { name: 'Tài khoản của tôi' }).waitFor();
        await page.getByLabel('Tên hiển thị').fill('Staging browser profile');
        await page.getByRole('button', { name: 'Lưu tài khoản' }).click();
        await page.getByText('Đã lưu thông tin tài khoản.').waitFor();
        await page.getByRole('link', { name: 'Đổi model hoặc kết nối AI' }).click();
        await page.getByRole('heading', { name: 'Kết nối AI cá nhân' }).waitFor();
        await page.getByRole('button', { name: 'Vào Công việc Fada', exact: true }).click();
        await page.waitForURL('**/fada/profile');
      } finally {
        await profileBrowser.close();
      }
    }
    const item = await request('/v1/fada-work', lead.key, 201, 'POST', {
      subject: 'Stage historical task', brief: 'Keep this task after member removal.', assignee: created.user_id,
      due_at: new Date(Date.now() + 3600000).toISOString(),
    });
    await request(accounts + '/' + created.user_id, member.key, 403, 'DELETE');
    await ownerRequest(accounts + '/' + created.user_id, 200, 'PATCH', { role: 'admin' });
    await request(accounts + '/' + created.user_id, lead.key, 404, 'DELETE');
    await ownerRequest(accounts + '/' + created.user_id, 200, 'PATCH', { role: 'member' });
    await request(accounts + '/' + created.user_id, lead.key, 200, 'DELETE');
    await browserRequest(profile, 403, 'GET', undefined, current.sender_id);
    await browserRequest(profile, 403, 'GET', undefined, pair.sender_id);
    await browserRequest(session, 401, 'POST', { username, password: newPassword });
    await assert.rejects(() => rpc(memberBrowser, 'agents.list', {}));
    await request('/v1/fada-work/' + item.id, lead.key, 200);
    created = undefined;
    console.log('PASS profile and password work via HTTP/WS; rotation revokes old password sessions; Lead removes only ordinary members and preserves existing tasks');
  } finally {
    memberBrowser?.close();
    browser.close();
    if (created) await rpc(socket, 'tenants.users.remove', { tenant_id: tenant.id, user_id: created.user_id });
    await rpc(socket, 'device.pair.revoke', { senderId: paired.sender_id, channel: 'browser' });
  }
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
    await page.getByRole('heading', { name: 'Kết nối AI cá nhân' }).waitFor();
    await page.getByRole('button', { name: 'Vào Công việc Fada', exact: true }).click();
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
    if (process.env.FADA_TEST_NATIVE_PERSONAL_CHAT === '1') {
      const lateSubject = 'Quá hạn ' + subject;
      await request('/v1/fada-work', lead.key, 201, 'POST', {
        subject: lateSubject, brief: 'Staging overdue filter', assignee: member.user,
        due_at: new Date(Date.now() - 3600000).toISOString(),
      });
      await manager.reload();
      await manager.getByRole('link', { name: /Quá hạn \(/ }).click();
      await manager.getByText(lateSubject, { exact: true }).waitFor();
      assert.equal(await manager.getByText(subject, { exact: true }).count(), 0);
      await manager.getByRole('link', { name: /Tất cả \(/ }).click();
      await manager.getByText(subject, { exact: true }).waitFor();
    }

    const employee = await login(member);
    await employee.getByRole('heading', { name: 'Việc của tôi' }).waitFor();
    await employee.getByText(subject, { exact: true }).click();
    if (process.env.FADA_TEST_NATIVE_PERSONAL_CHAT === '1') {
      await employee.waitForURL(/\?task=/);
      await employee.reload();
      await employee.getByRole('heading', { name: subject, exact: true }).waitFor();
    }
    await employee.getByRole('button', { name: 'Nhận việc', exact: true }).click();
    await employee.getByRole('button', { name: 'Kết nối model', exact: true }).waitFor();
    assert.equal(await employee.getByRole('button', { name: 'Chạy agent', exact: true }).isEnabled(), false);
    await employee.getByLabel('Kết quả công việc', { exact: true }).fill('Bản nộp thủ công');
    await employee.getByRole('button', { name: 'Nộp bài', exact: true }).click();
    await employee.getByText('Bản nộp thủ công', { exact: true }).waitFor();

    await manager.reload();
    if (process.env.FADA_TEST_NATIVE_PERSONAL_CHAT === '1') {
      await manager.getByRole('link', { name: /Chờ duyệt \(/ }).click();
    }
    await manager.getByText(subject, { exact: true }).click();
    await manager.getByText('Bản nộp thủ công', { exact: true }).waitFor();
    await manager.getByRole('button', { name: 'Duyệt', exact: true }).click();
    await manager.getByText(/^Đã duyệt ·/).waitFor();
    console.log('PASS native token login and personal setup, Lead and Member UI workflow without a model');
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
    if (process.env.FADA_TEST_PAIRING) await stagingPairing(socket, tenant, member, other, lead);
    if (process.env.FADA_TEST_ACCOUNTS) await accountsFlow(socket, tenant, lead, member, await account('owner'));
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
