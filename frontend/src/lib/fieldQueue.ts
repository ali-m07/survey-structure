import { apiClient, SURVEY_API } from "../services/api";
import type { Survey } from "../types/survey";

type Package = Survey & {offline: {ticket:string; revision:number; ttl_seconds:number}};
export type FieldSurvey = { survey:Package; token?:string; expires:number };
type Envelope = { surveyId:number; expires:number; payload:{
  ticket:string; token?:string; response_id:string; language:string; answers:unknown[];
}};
type Cipher = { iv: Uint8Array; data:ArrayBuffer };
const base = SURVEY_API + "/public/surveys/";
const name = "survey-field-v1";
const keyId = "device";
const packId = "package";

function database() {
  if (!window.isSecureContext || !crypto?.subtle || !crypto.randomUUID || !window.indexedDB) throw Error("Storage unavailable");
  return new Promise<IDBDatabase>((resolve,reject) => {
    const req = indexedDB.open(name,1);
    req.onupgradeneeded = () => req.result.createObjectStore("queue");
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function transaction<T>(mode:IDBTransactionMode, run:(store:IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await database();
  try {
    return await new Promise<T>((resolve,reject) => {
      const tx = db.transaction("queue",mode);
      const request = run(tx.objectStore("queue"));
      tx.oncomplete = () => resolve(request.result);
      tx.onabort = () => reject(tx.error);
    });
  } finally { db.close(); }
}

export async function pending() {
  const ids = await transaction("readonly", store => store.getAllKeys());
  return ids.filter((id): id is string => typeof id === "string" && id !== keyId && id !== packId);
}

export async function forgetDevice() {
  await transaction("readwrite", store => store.clear());
}

async function deviceKey():Promise<CryptoKey> {
  const read = () => transaction("readonly", store => store.get(keyId));
  const existing = await read();
  if (existing) return existing;
  if ((await pending()).length) throw Error("Device key missing");
  const key = await crypto.subtle.generateKey({name:"AES-GCM",length:256},false,["encrypt","decrypt"]);
  try { await transaction("readwrite", store => store.add(key,keyId)); }
  catch (error) { if (!(error instanceof DOMException && error.name === "ConstraintError")) throw error; }
  return read();
}

export async function prepare(id:number, token?:string):Promise<FieldSurvey> {
  if (!Number.isSafeInteger(id) || id <= 0) throw Error("Invalid id");
  const start = Date.now();
  const survey = await apiClient.request<Package>(base + id + "/offline/" + (token ? "?token=" + encodeURIComponent(token) : ""), "GET", undefined, true);
  const info = survey.offline;
  if (survey.id !== id || survey.settings?.offline !== true || survey.settings.sensitive || survey.settings.exam ||
    !info?.ticket || !Number.isInteger(info.revision) || !(info.ttl_seconds > 0 && info.ttl_seconds <= 86400))
    throw Error("Not available");
  const pack = {survey,token,expires:start + info.ttl_seconds * 1000};
  const encrypted = await seal(packId,pack);
  await transaction("readwrite",store => store.put(encrypted,packId));
  return pack;
}

async function seal(id:string, value:unknown) {
  const key = await deviceKey();
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const data = await crypto.subtle.encrypt({name:"AES-GCM",iv,additionalData:new TextEncoder().encode(id)},key,
    new TextEncoder().encode(JSON.stringify(value)));
  return {iv,data};
}

async function open<T>(id:string):Promise<T|undefined> {
  const item:Cipher = await transaction("readonly",store => store.get(id));
  if (!item) return;
  const plain = await crypto.subtle.decrypt({name:"AES-GCM",iv:new Uint8Array(item.iv),additionalData:new TextEncoder().encode(id)},await deviceKey(),item.data);
  return JSON.parse(new TextDecoder().decode(plain));
}

export async function discardPackage() {
  await transaction("readwrite",store => store.delete(packId));
}

export async function restorePackage() {
  const pack = await open<FieldSurvey>(packId);
  if (!pack) return;
  if (Date.now() < pack.expires) return pack;
  await discardPackage();
}

export async function enqueue(pack:FieldSurvey, answers:unknown[], language:string) {
  if (Date.now() >= pack.expires) throw Error("Expired");
  const response_id = crypto.randomUUID();
  const message:Envelope = {surveyId:pack.survey.id, expires:pack.expires,
    payload:{ticket:pack.survey.offline.ticket,token:pack.token,response_id,answers,language}};
  const cipher = await seal(response_id,message);
  await transaction("readwrite",store => {
    store.delete(packId);
    return store.add(cipher,response_id);
  });
}

export async function syncPending() {
  const ids = await pending();
  if (!ids.length) return;
  for (const id of ids) {
    const entry = await open<Envelope>(id);
    if (!entry) continue;
    if (id !== entry.payload.response_id) throw Error("Invalid response");
    const receipt = await apiClient.request<{id:number;status:string}>(base + entry.surveyId + "/sync/","POST",entry.payload,true);
    if (!receipt?.id || receipt.status !== "completed") throw Error("Receipt missing");
    await transaction("readwrite",store => store.delete(id));
  }
}
