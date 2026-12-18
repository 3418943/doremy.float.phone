import {createBackupBlob, importBackupBlob, readBackupManifest} from "/lib/data-management/backup.mjs";
import {hydrateKvDb, isKvHydrated, kvGet, kvSetAsync} from "/lib/kv-db.mjs";
import {loadMemoryEntries, saveMemoryEntry} from "/lib/memory-storage.mjs";

const when = "2026-12-17T01:00:00.000Z";
const bytes = Uint8Array.from({length: 3072}, (_, i) => i % 251);
const imageURL = "data:image/png;base64," + btoa(String.fromCharCode(...bytes));
const fixtures = {
  character: {id: "fixture-character", name: "合成角色🐟"},
  story: {id: "fixture-story", text: "合成剧本\u0000\n💬", assets: [imageURL, imageURL]},
  memory: {id: "fixture-memory", characterId: "fixture-character", sourceApp: "chat",
           type: "long_term", content: "合成记忆", importance: 0.75, createdAt: when, updatedAt: when},
  message: {id: "fixture-message", sessionId: "fixture-session", content: "合成对话：蓝鲸🌟",
            createdAt: when, role: "user"},
};
const flagsKey = "ai_phone_idb_migrated_v1";
const settingsKey = "ai_phone_follow_up_config_v1";
const themeKey = "ai_phone_theme_profile_v1";
const charKey = "ai_phone_characters_v1";
const storyKey = "ai_phone_story_scheme_repo_v1";
const chatDb = "AiPhoneChatDB";
const chatStore = "messages";
const memoryDb = "ai_phone_memory_db_v1";
const memoryStore = "memories";

function req(request) {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function txDone(tx) {
  return new Promise((resolve, reject) => {
    tx.oncomplete = resolve;
    tx.onabort = tx.onerror = () => reject(tx.error);
  });
}

async function readChat(id = fixtures.message.id) {
  if (!(await indexedDB.databases()).some((db) => db.name === chatDb)) return null;
  const db = await req(indexedDB.open(chatDb));
  try {
    if (!db.objectStoreNames.contains(chatStore)) return null;
    const store = db.transaction(chatStore).objectStore(chatStore);
    return await req(store.get(id)) ?? null;
  } finally {
    db.close();
  }
}

async function digest(blob) {
  if (!(blob instanceof Blob)) throw Error("media_not_blob");
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", await blob.arrayBuffer())))
    .map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function kvReady() {
  await hydrateKvDb();
  if (!isKvHydrated()) throw Error("kv_not_hydrated");
}

async function seed() {
  await kvReady();
  const dbopen = indexedDB.open(chatDb);
  dbopen.onupgradeneeded = () => {
    dbopen.result.createObjectStore(chatStore, {keyPath: "id"})
      .createIndex("fixture_session", "sessionId", {unique: false});
  };
  const db = await req(dbopen);
  try {
    const tx = db.transaction(chatStore, "readwrite");
    const commit = txDone(tx);
    tx.objectStore(chatStore).put({...fixtures.message,
      picture: new Blob([bytes], {type: "image/png"})});
    await commit;
  } finally {
    db.close();
  }
  await saveMemoryEntry(fixtures.memory);
  await kvSetAsync(charKey, JSON.stringify([fixtures.character]));
  await kvSetAsync(storyKey, JSON.stringify({schemes: [fixtures.story]}));
  await kvSetAsync(settingsKey, JSON.stringify({enabled: false}));
  await kvSetAsync(themeKey, JSON.stringify({theme: "fixture-night"}));
  localStorage.setItem(flagsKey, "fixture-old-migration");
}

async function inspect() {
  await kvReady();
  const message = await readChat();
  const knownMemory = (await indexedDB.databases()).some((db) => db.name === memoryDb);
  const memories = knownMemory ? await loadMemoryEntries(fixtures.character.id) : [];
  let indexMatch = null;
  if (knownMemory) {
    const db = await req(indexedDB.open(memoryDb));
    try {
      const store = db.transaction(memoryStore).objectStore(memoryStore);
      const found = await req(store.index("by_character").get(fixtures.character.id));
      indexMatch = found?.id ?? null;
    } finally {
      db.close();
    }
  }
  const prefs = JSON.parse(kvGet(storyKey) || "null");
  const story = prefs?.schemes?.[0] ?? null;
  return {
    chat: message ? {...message, picture: {sha256: await digest(message.picture),
                                          size: message.picture.size,
                                          type: message.picture.type}} : null,
    memory: memories, memoryIndex: indexMatch, cards: JSON.parse(kvGet(charKey) || "null"),
    story: story ? {...story, assets: story.assets.map((s) => s === imageURL)} : null,
    settings: JSON.parse(kvGet(settingsKey) || "null"), theme: JSON.parse(kvGet(themeKey) || "null"),
    marker: localStorage.getItem(flagsKey), newOnly: kvGet("float_rehearsal_target_marker"),
  };
}

const cloudKey = "ai_phone_cloud_backup_config_v1";
const taskKey = "ai_phone_timed_wake_schedules_v1";

async function repairSource() {
  await kvReady();
  await kvSetAsync(charKey, JSON.stringify([fixtures.character, {id: "source-new", name: "source-extra"}]));
  await kvSetAsync(cloudKey, JSON.stringify({fixture: "source-only"}));
  await kvSetAsync(taskKey, JSON.stringify(["source-task"]));
  await saveMemoryEntry({...fixtures.memory, id: "source-memory", content: "source-extra"});
  const db = await req(indexedDB.open(chatDb));
  try {
    const tx = db.transaction(chatStore, "readwrite");
    const commit = txDone(tx);
    tx.objectStore(chatStore).add({...fixtures.message, id: "source-message"});
    await commit;
  } finally {
    db.close();
  }
  const {blob} = await createBackupBlob(undefined, {includeCloudCredentials: true});
  return Array.from(new Uint8Array(await blob.arrayBuffer()));
}

async function repairTarget() {
  await kvReady();
  await kvSetAsync(charKey, JSON.stringify([{...fixtures.character, name: "target-edit"},
                                           {id: "target-new", name: "target-extra"}]));
  await saveMemoryEntry({...fixtures.memory, content: "target-edit"});
  await kvSetAsync(settingsKey, JSON.stringify({enabled: true}));
  localStorage.setItem(flagsKey, "target-marker");
}

async function repairState() {
  await kvReady();
  const state = await inspect();
  return {
    cards: state.cards, existingChat: state.chat?.content,
    newChat: (await readChat("source-message"))?.content ?? null,
    memories: state.memory.map(({id, content}) => [id, content]).sort(),
    settings: state.settings, marker: state.marker, cloud: kvGet(cloudKey), tasks: kvGet(taskKey),
  };
}

const linkedMediaDb = "AiPhoneMediaCacheDB";
const linkedMediaId = "fixture-linked-media";
const linkedRef = "media-store://" + linkedMediaId;
const linkedCases = [
  ["linked-direct", {mediaUrl: linkedRef}],
  ["linked-generated", {mediaData: {imageGenerationMediaRef: linkedRef}}],
  ["linked-call", {mediaData: {callAudioRef: linkedRef}}],
  ["linked-multi", {mediaData: {imageRefs: [imageURL, linkedRef]}}],
  ["plain-text", {content: linkedRef}],
];

async function setLinkedAttachment(mode = "write") {
  const open = indexedDB.open(linkedMediaDb);
  open.onupgradeneeded = () => open.result.createObjectStore("entries", {keyPath: "id"});
  const db = await req(open);
  try {
    const tx = db.transaction("entries", "readwrite");
    const commit = txDone(tx);
    const store = tx.objectStore("entries");
    if (mode === "delete") store.delete(linkedMediaId);
    else store.put({id: linkedMediaId, mimeType: "image/png", mediaCategory: "image",
      blob: new Blob([mode === "empty" ? "" : bytes], {type: "image/png"})});
    await commit;
  } finally { db.close(); }
}

window.floatDrill = {
  setLinkedAttachment,
  async makeLinkedZip() {
    await seed();
    await setLinkedAttachment();
    const db = await req(indexedDB.open(chatDb));
    try {
      const tx = db.transaction(chatStore, "readwrite");
      const commit = txDone(tx);
      for (const [id, fields] of linkedCases) tx.objectStore(chatStore).add({...fixtures.message, ...fields, id});
      await commit;
    } finally { db.close(); }
    const {blob} = await createBackupBlob(["chat"]);
    return Array.from(new Uint8Array(await blob.arrayBuffer()));
  },
  async linkedState() {
    return {
      rows: (await Promise.all(linkedCases.map(async ([id]) => (await readChat(id))?.id ?? null))),
      cacheExists: (await indexedDB.databases()).some(db => db.name === linkedMediaDb),
    };
  },
  repairSource, repairTarget, repairState,
  async repair(data, options = {missingOnly: true}, selected) {
    const blob = new Blob([Uint8Array.from(data)], {type: "application/zip"});
    return importBackupBlob(blob, selected, options);
  },
  seed,
  inspect,
  async targetOnly() {
    await kvReady();
    await kvSetAsync("float_rehearsal_target_marker", "new-only");
  },
  async editChat() {
    const row = await readChat();
    if (!row) throw Error("missing_destination_chat");
    const db = await req(indexedDB.open(chatDb));
    try {
      const tx = db.transaction(chatStore, "readwrite");
      const commit = txDone(tx);
      tx.objectStore(chatStore).put({...row, content: "updated-by-new-origin"});
      await commit;
    } finally {
      db.close();
    }
  },
  async makeZip() {
    const {blob, manifest, warnings} = await createBackupBlob();
    return {bytes: Array.from(new Uint8Array(await blob.arrayBuffer())), manifest,
            warnings: warnings.length};
  },
  async importZip(data) {
    await kvReady();
    const blob = new Blob([Uint8Array.from(data)], {type: "application/zip"});
    const manifest = await readBackupManifest(blob);
    const result = await importBackupBlob(blob, undefined, {overwrite: false});
    return {result, recordedSource: manifest.origin};
  },
};
