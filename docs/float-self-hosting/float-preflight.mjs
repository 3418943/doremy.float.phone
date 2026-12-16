#!/usr/bin/env node
// Float offline preflight. Requires Node 24 and --experimental-vm-modules.
// Only the reviewed, hash-pinned source subset is evaluated. No production I/O.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import vm from 'node:vm';
import {stripTypeScriptTypes} from 'node:module';

const commit = 'd0104ef79e73a5dff29844f76f28aae038b41590';
const pins = {
  "lib/self-hosting.ts": [
    227,
    "cb012644de0712d04ec9081099f9613fac3de764"
  ],
  "lib/server/account-auth.ts": [
    12294,
    "c1af31dd3c715fce7365f86a8ad0f7957f63ed65"
  ],
  "middleware.ts": [
    3086,
    "1f49ae3bc7f37d036079cacf8ec73eb89d1a5678"
  ],
  "scripts/local-next-server.mjs": [
    2615,
    "287fe4dd3fe32f4a0be17bf0cec04b51d8856a0d"
  ],
  "app/api/auth/login/route.ts": [
    5341,
    "20aa47bec8eb4153aabb19a34bae2e999a1ce6b7"
  ],
  "lib/account-cookie-constants.ts": [
    126,
    "5698286a0a84fd79feb73a4b1555ad810dabd8da"
  ],
  "lib/account-gate-cookie.ts": [
    2215,
    "96937e8f665e049540345126812fe7366fef7c4d"
  ],
  "lib/server/login-rate-limit.ts": [
    2330,
    "ffb424978b814e5fa4d9b7a1138477417f472307"
  ],
  "lib/server/supabase-rest.ts": [
    2222,
    "ca0bd69beb0f096b33aa091569e1111fd991ef1f"
  ],
  "app/api/auth/me/route.ts": [
    2045,
    "e232bd7e13f1c88a64c4037c217a0e908e98f35d"
  ],
  "app/api/auth/logout/route.ts": [
    814,
    "22e58520bf94d8c9deb84db0c5d736a9cc41a478"
  ],
  "app/api/auth/change-password/route.ts": [
    1873,
    "ae9ad2df872f8acf6521395d1491b427d2b07305"
  ],
  "app/api/online/config/route.ts": [
    1249,
    "c55894293c8094974d40a339878ee84c4d659f34"
  ]
};
const results = [];
let phase = 'arguments';
function readPinned(root, name) {
  const [size, sha] = pins[name];
  let p = root;
  const parts = name.split('/');
  for (const part of parts) {
    p = path.join(p, part);
    const st = fs.lstatSync(p);
    if (st.isSymbolicLink()) throw Error();
    if (part !== parts.at(-1) && !st.isDirectory()) throw Error();
  }
  const fd = fs.openSync(p, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0) | (fs.constants.O_NONBLOCK || 0));
  try {
    const st = fs.fstatSync(fd);
    if (!st.isFile() || st.nlink !== 1 || st.size !== size) throw Error();
    const src = Buffer.alloc(size);
    if (fs.readSync(fd, src, 0, size, 0) !== size) throw Error();
    const actual = crypto.createHash('sha1').update('blob '+size+'\0').update(src).digest('hex');
    if (actual !== sha) throw Error();
    return src.toString('utf8');
  } finally { fs.closeSync(fd); }
}
const rnd = () => crypto.randomBytes(20).toString('hex');
function check(title, fn) {
  phase = title;
  return Promise.resolve().then(fn).then(() => results.push(title));
}

async function run() {
  if (process.argv.length !== 3 || !vm.SourceTextModule || Number(process.versions.node.split('.')[0]) < 24) {
    throw Error();
  }
  const root = fs.realpathSync(process.argv[2]);
  const source = new Map();
  for (const name of Object.keys(pins)) {
    phase = 'pin: ' + name;
    source.set(name, readPinned(root, name));
  }
  results.push('pinned_source_' + source.size);
  phase = 'module loading';
  const env = Object.assign(Object.create(null),{
    NODE_ENV:'production', SUPABASE_URL:'https://fixture.invalid/',
    SUPABASE_SERVICE_ROLE_KEY:rnd(), ACCOUNT_GATE_SECRET:rnd(), SUPABASE_ANON_KEY:rnd(),
    NEXT_PUBLIC_SELF_HOSTED_MODE:'false'
  });
  const passwd = rnd(), invite = rnd();
  const users = new Map(), sessions = new Map(), writes = [];
  const fixture = {rpc:true, currentRpc:true, used:false, legacyReads:0, unexpected:0, queries:0};
  const json = (value, status = 200) => ({ok:status < 400, status, text:async()=>JSON.stringify(value)});
  const problem = (message, status = 400) => json({message},status);
  async function fakeFetch(url, init) {
    const u = new URL(url);
    if (u.origin !== 'https://fixture.invalid' || !u.pathname.startsWith('/rest/v1/') ||
        init.cache !== 'no-store' || init.headers.apikey !== env.SUPABASE_SERVICE_ROLE_KEY ||
        init.headers.Authorization !== 'Bearer '+env.SUPABASE_SERVICE_ROLE_KEY) {
      fixture.unexpected++; throw Error();
    }
    fixture.queries++;
    const table = u.pathname.slice('/rest/v1/'.length);
    const body = init.body ? JSON.parse(init.body) : {};
    const method = init.method || 'GET';
    const eq = (k) => (u.searchParams.get(k)||'').replace(/^eq\./,'');
    const live = (s) => s && Date.parse(s.expires_at) > Date.now();
    if(table==='app_users' && method==='GET') {
      const row = [...users.values()].find(x=>eq('id') ? x.id===eq('id') : x.username===eq('username'));
      return json(row ? [row] : []);
    }
    if(table==='rpc/app_register_account' && method==='POST') {
      if(!fixture.rpc) return problem('PGRST202',404);
      if(body.p_code !== invite) return problem('activation_code_expired');
      if(fixture.used) return problem('activation_code_exhausted');
      fixture.used = true;
      const row = {id:body.p_id, username:body.p_username, password_hash:body.p_password_hash,
                   display_name:body.p_display_name, status:'active'};
      users.set(row.id,row); writes.push('register');
      return json([row]);
    }
    if(table==='activation_codes' && method==='GET') {
      fixture.legacyReads++;
      // No legacy code in the fixture. Never emulate approval of a non-atomic registration.
      return json([]);
    }
    if(table==='app_users' && method==='PATCH' && users.has(eq('id'))) {
      Object.assign(users.get(eq('id')),body);
      writes.push(body.password_hash ? 'password' : 'touch');
      return json([]);
    }
    if(table==='app_sessions' && method==='POST') {
      sessions.set(body.token_hash, body); writes.push('new_session'); return json([]);
    }
    if(table==='rpc/app_get_current_account' && method==='POST') {
      if(!fixture.currentRpc) return problem('PGRST202',404);
      const s = sessions.get(body.p_token_hash);
      const row = live(s) && users.get(s.user_id);
      return json(row && row.status==='active' ? [row] : []);
    }
    if(table==='app_sessions' && method==='GET') {
      const s=sessions.get(eq('token_hash'));
      return json(live(s) ? [{...s,last_seen_at:new Date().toISOString()}] : []);
    }
    if(table==='app_sessions' && method==='DELETE') {
      sessions.delete(eq('token_hash')); writes.push('logout'); return json([]);
    }
    fixture.unexpected++; throw Error();
  }
  const NextResponse = {
    next:()=>({pass:true}),
    json:(body, opts={})=> {
      const issued = new Map();
      return {body,status:opts.status??200,headers:opts.headers??{},issued,
        cookies:{set:(key,value,options)=>issued.set(key,{value,...options})}};
    }
  };
  function req(body={}, jar=new Map(), pathname='/api/black-market/wallet') {
    const headers = new Headers({'cookie':[...jar].map(([k,v])=>k+'='+encodeURIComponent(v.value)).join('; ')});
    return {headers,nextUrl:{pathname},cookies:{get:key=>jar.get(key)},json:async()=>body};
  }
  const launch = {listens:[]};
  const next = (opts) => {
    launch.next=opts;
    return {prepare:async()=>{},getRequestHandler:()=>async(_req,res)=>{res.handled = true;}};
  };
  const http = {createServer:(handler)=>({listen:(port,host,ready)=>{
    launch.listens.push({port,host}); launch.handle=handler; ready();
  }})};
  const mockProcess = {env,argv:['node','server','--prod'],cwd:()=>'/isolated',exit:()=>{launch.bad=true;}};
  const context = vm.createContext({
    crypto:crypto.webcrypto, Buffer, TextEncoder, btoa, fetch:fakeFetch,
    console:{log(){},warn(){},error(){launch.bad=true;}}, process:mockProcess
  },{codeGeneration:{strings:false,wasm:false}});
  const modules = new Map();
  const inject = (key,exports) => modules.set(key,new vm.SyntheticModule(Object.keys(exports),function(){
    for(const [k,v] of Object.entries(exports)) this.setExport(k,v);
  },{context,identifier:key}));
  inject('next/server',{NextResponse}); inject('crypto',{default:crypto});
  inject('node:http',{default:http}); inject('node:path',{default:path.posix}); inject('next',{default:next});
  for (const [name,raw] of source) {
    const code = name.endsWith('.ts') ? stripTypeScriptTypes(raw) : raw;
    modules.set(name,new vm.SourceTextModule(code,{context,identifier:name}));
  }
  function linker(spec,ref) {
    if(modules.has(spec)) return modules.get(spec);
    let id = spec.startsWith('@/') ? spec.slice(2) : path.posix.join(path.posix.dirname(ref.identifier),spec);
    if(!modules.has(id+'.ts')) throw Error();
    return modules.get(id+'.ts');
  }
  async function load(id) {
    const m=modules.get(id);
    if(m.status==='unlinked') await m.link(linker);
    if(m.status==='linked') await m.evaluate({timeout:3000});
    return m.namespace;
  }
  const login = (await load('app/api/auth/login/route.ts')).POST;
  const me = (await load('app/api/auth/me/route.ts')).GET;
  const logout = (await load('app/api/auth/logout/route.ts')).POST;
  const change = (await load('app/api/auth/change-password/route.ts')).POST;
  const online = (await load('app/api/online/config/route.ts')).GET;
  const middleware = (await load('middleware.ts')).middleware;
  const {ACCOUNT_SESSION_COOKIE:SID, ACCOUNT_GATE_COOKIE:GATE} = await load('lib/account-cookie-constants.ts');
  const auth=await load('lib/server/account-auth.ts');
  const accountName='fake_owner';
  const credentials={username:accountName,password:passwd};
  let jar, uid;
  await check('node_prod_listener_mock',async()=>{
    await load('scripts/local-next-server.mjs');
    assert.deepEqual(launch.listens,[{host:'127.0.0.1',port:3001}]);
    assert.equal(launch.next.dev,false); assert(!launch.bad);
    const fake={}; await launch.handle({},fake); assert.equal(fake.handled,true);
  });
  await check('missing_backend_rejected',async()=>{
    const prior=env.SUPABASE_SERVICE_ROLE_KEY;
    delete env.SUPABASE_SERVICE_ROLE_KEY;
    assert.equal((await login(req(credentials))).status,503);
    assert.equal((await me(req())).status,503);
    env.SUPABASE_SERVICE_ROLE_KEY=prior;
    assert.equal(fixture.queries,0);
  });
  await check('guest_api_denied',async()=>{
    assert.equal((await middleware(req())).status,401);
    assert.equal((await me(req())).body.account,null);
    assert.equal((await change(req())).status,401);
    assert.equal(fixture.queries,0);
  });
  await check('mode_truth_table_local_user',async()=>{
    for(const mode of ['1','true','yes','on',' TRUE ']){
      env.NEXT_PUBLIC_SELF_HOSTED_MODE=mode;
      assert.equal((await middleware(req())).pass,true);
      assert.equal((await me(req())).body.account.id,'local_user');
    }
    for(const mode of ['','0','off','no','false']){
      env.NEXT_PUBLIC_SELF_HOSTED_MODE=mode;
      assert.equal((await middleware(req())).status,401);
      assert.equal((await me(req())).body.account,null);
    }
    assert.equal(fixture.queries,0);
  });
  await check('no_invite_no_registration',async()=>{
    assert.equal((await login(req(credentials))).status,400);
    assert.equal(writes.length,0);
  });
  await check('expired_invite_no_registration',async()=>{
    const r=await login(req({...credentials,activationCode:rnd()}));
    assert.equal(r.status,400); assert.equal(r.issued.size,0);
    assert.equal(writes.length,0);
  });
  await check('missing_rpc_legacy_path_detected',async()=>{
    fixture.rpc=false;
    const r=await login(req({...credentials,activationCode:invite}));
    assert.equal(fixture.legacyReads,1); assert.equal(r.status,400);
    assert.equal(r.issued.size,0); assert.equal(writes.length,0);
    fixture.rpc=true;
  });
  await check('registration_rpc_cookie_and_hash',async()=>{
    const r=await login(req({...credentials,activationCode:invite}));
    assert.equal(r.status,200);
    assert.deepEqual(writes,['register','touch','new_session']);
    assert.equal(fixture.legacyReads,1);
    jar=r.issued; uid=r.body.account.id;
    assert.equal(jar.size,2);
    for(const name of [SID,GATE]){
      const c=jar.get(name);
      assert(c.httpOnly && c.secure && c.sameSite==='lax' && c.path==='/' && c.maxAge>0);
    }
    const stored=users.get(uid).password_hash;
    assert.notEqual(stored,passwd); assert(auth.verifyPassword(passwd,stored));
    assert(!('password_hash' in r.body.account));
    assert(!JSON.stringify(r.body).includes(jar.get(SID).value));
    assert(sessions.has(auth.hashSessionToken(jar.get(SID).value)));
    assert(!sessions.has(jar.get(SID).value));
  });
  await check('used_invite_rejected_by_rpc',async()=>{
    const r=await login(req({...credentials,username:'second_user',activationCode:invite}));
    assert.equal(r.status,400); assert.equal(r.issued.size,0); assert.equal(users.size,1);
    assert.equal(fixture.legacyReads,1);
  });
  await check('existing_login_without_invite',async()=>{
    const r=await login(req(credentials)); assert.equal(r.status,200);
    assert.equal(r.body.account.id,uid);
    assert.equal(writes.filter(k=>k==='register').length,1);
    assert.notEqual(r.issued.get(SID).value,jar.get(SID).value);
    await logout(req({},r.issued));
  });
  await check('session_refresh_and_gate',async()=>{
    assert((await middleware(req({},jar))).pass);
    const stale=new Map([[SID,jar.get(SID)]]);
    assert.equal((await middleware(req({},stale))).status,401);
    const r=await me(req({},stale)); assert.equal(r.body.account.id,uid);
    stale.set(GATE,r.issued.get(GATE));
    assert((await middleware(req({},stale))).pass);
    assert(!('password_hash' in r.body.account));
  });
  await check('read_only_legacy_session_lookup',async()=>{
    fixture.currentRpc=false;
    assert.equal((await me(req({},jar))).body.account.id,uid);
    fixture.currentRpc=true;
  });
  await check('gate_rotation_needs_refresh',async()=>{
    env.ACCOUNT_GATE_SECRET=rnd();
    assert.equal((await middleware(req({},jar))).status,401);
    const r=await me(req({},jar)); assert.equal(r.body.account.id,uid);
    jar.set(GATE,r.issued.get(GATE)); assert((await middleware(req({},jar))).pass);
  });
  await check('disabled_account_rejected',async()=>{
    users.get(uid).status='disabled';
    assert.equal((await login(req(credentials))).status,403);
    assert.equal((await me(req({},jar))).body.account,null);
    users.get(uid).status='active';
  });
  await check('change_password_old_check_and_new_login',async()=>{
    const nextPassword = rnd();
    assert.equal((await change(req({oldPassword:rnd(),newPassword:nextPassword},jar))).status,400);
    assert.equal((await change(req({oldPassword:passwd,newPassword:nextPassword},jar))).status,200);
    assert.equal((await login(req(credentials))).status,401);
    const r=await login(req({...credentials,password:nextPassword}));
    assert.equal(r.status,200); assert.equal(r.body.account.id,uid);
    await logout(req({},r.issued));
  });
  await check('online_config_public_key_only',async()=>{
    const r=await online();
    assert.equal(r.body.anonKey,env.SUPABASE_ANON_KEY);
    assert(!JSON.stringify(r.body).includes(env.SUPABASE_SERVICE_ROLE_KEY));
    delete env.SUPABASE_ANON_KEY; assert.equal((await online()).body.configured,false);
  });
  await check('logout_revokes_synthetic_session_and_clears_cookies',async()=>{
    const r=await logout(req({},jar));
    assert.equal(r.status,200);
    for(const name of [SID,GATE]) assert.equal(r.issued.get(name).maxAge,0);
    assert.equal((await me(req({},jar))).body.account,null);
    assert.equal(sessions.size,0);
    assert.equal(fixture.unexpected,0);
  });
  console.log(JSON.stringify({baseline:commit, scope:'source handlers + synthetic adapters only',
    node:process.version, architecture:process.arch, pinnedFiles:source.size,
    passed:results.length, checks:results, readiness:'NOT_ASSESSED', network:'no sockets, no live requests'},null,2));
}
run().catch(()=>{
  // Never print paths supplied by callers, code, request details, credentials or cookies.
  console.error(JSON.stringify({failed:phase,passedBeforeFailure:results.length,
    advice:'Use Node 24 with --experimental-vm-modules and a clean LF checkout at '+commit+'. No deployment verdict.'}));
  process.exitCode=1;
});
