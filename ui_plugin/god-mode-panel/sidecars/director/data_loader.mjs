/**
 * Pure Node ESM data loader, Context Window transcript tailer, multi-folder
 * repository customs detector, and atomic human-gate toggle engine for the
 * God Mode v2.0.0 Company Director Right Side-Panel.
 *
 * Uses ONLY Node built-in modules: node:fs, node:path, node:os, node:child_process.
 */
import { execFileSync } from 'node:child_process';
import {
  closeSync,
  existsSync,
  fstatSync,
  fsyncSync,
  mkdirSync,
  openSync,
  readFileSync,
  readSync,
  realpathSync,
  renameSync,
  unlinkSync,
  writeSync,
} from 'node:fs';
import { homedir } from 'node:os';
import { basename, dirname, isAbsolute, join, normalize, resolve, sep } from 'node:path';

const PRACTICAL_TOKEN_THRESHOLD = 400000;
const TRANSCRIPT_TAIL_BYTES = 65536;
const DEFAULT_CUSTOMS_CACHE_TTL_MS = 30000;
const ACTIVE_TREE_STATUSES = new Set(['ACTIVE', 'WAITING_HUMAN', 'BLOCKED']);
const ACTIVE_NODE_STATUSES = new Set(['ACTIVE', 'WAITING_HUMAN', 'BLOCKED']);
const FORBIDDEN_PROTO_KEYS = new Set(['__proto__', 'constructor', 'prototype']);
const DEFAULT_GATE_ORDER = ['deploy', 'spend', 'client_comm'];

const _gitProbeCache = new Map();
const _gitIdentityCache = new Map();
const _gitStatusCache = new Map();

export function clearCustomsCache() {
  _gitProbeCache.clear();
  _gitIdentityCache.clear();
  _gitStatusCache.clear();
}

function expandHome(rawPath, home = homedir()) {
  const s = String(rawPath || '').trim();
  if (!s) return '';
  if (s === '~') return home;
  if (s.startsWith('~/') || s.startsWith('~\\')) {
    return join(home, s.slice(2));
  }
  return s;
}

function safeRealpath(targetPath) {
  const raw = String(targetPath || '').trim();
  if (!raw) return '';
  try {
    return realpathSync(raw);
  } catch {
    return normalize(resolve(raw));
  }
}

function readJsonObjectSafe(filePath) {
  if (!filePath || !existsSync(filePath)) return null;
  try {
    const parsed = JSON.parse(readFileSync(filePath, 'utf-8'));
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

export function resolveLocalConfig(options = {}) {
  const home = options.homeDir || homedir();
  const explicit =
    options.localConfigPath ||
    (process.env.GOD_MODE_LOCAL_CONFIG || '').trim() ||
    join(home, '.gemini', 'config', 'god-mode-local.json');
  const resolvedPath = expandHome(explicit, home);
  const data = readJsonObjectSafe(resolvedPath);
  return { path: resolvedPath, exists: Boolean(data), config: data || {} };
}

export function resolveLanguage(options = {}) {
  const explicit = String(options.language || process.env.GOD_MODE_LANG || '')
    .trim()
    .toLowerCase();
  if (explicit === 'it' || explicit === 'en') return explicit;

  const { exists, config } = resolveLocalConfig(options);
  if (exists) {
    const raw = String(config.language || config?.status_bar?.lang || '')
      .trim()
      .toLowerCase();
    if (raw === 'en') return 'en';
    if (raw === 'it') return 'it';
    return 'it';
  }
  return 'en';
}

export function resolveRuntimeDir(options = {}) {
  const home = options.homeDir || homedir();
  if (options.runtimeDir && String(options.runtimeDir).trim()) {
    return resolve(expandHome(options.runtimeDir, home));
  }

  const envRuntime = (process.env.GOD_MODE_RUNTIME_DIR || '').trim();
  if (envRuntime) {
    return resolve(expandHome(envRuntime, home));
  }

  const { config } = resolveLocalConfig(options);
  const cfgRuntime = String(config.runtime_dir || '').trim();
  if (cfgRuntime) {
    return resolve(expandHome(cfgRuntime, home));
  }

  const skillRuntime = join(home, '.gemini', 'config', 'skills', 'god-mode', 'runtime');
  if (existsSync(join(skillRuntime, 'registry.json'))) {
    return skillRuntime;
  }

  return join(home, '.gemini', 'god-mode', 'runtime');
}

export function resolveAppDataDir(options = {}) {
  const home = options.homeDir || homedir();
  if (options.appDataDir && String(options.appDataDir).trim()) {
    return resolve(expandHome(options.appDataDir, home));
  }
  const envAppData = (process.env.GOD_MODE_APPDATA_DIR || '').trim();
  if (envAppData) {
    return resolve(expandHome(envAppData, home));
  }
  return join(home, '.gemini', 'antigravity');
}

function isSafeChatSegment(chatId) {
  if (typeof chatId !== 'string') return false;
  const trimmed = chatId.trim();
  if (!trimmed || trimmed === '.' || trimmed === '..') return false;
  if (trimmed.includes('..') || trimmed.includes('/') || trimmed.includes('\\')) return false;
  return true;
}

function classifyMemoryPct(pct, lang) {
  if (pct < 60) {
    return {
      color: 'green',
      status_label: lang === 'it' ? 'Pulita' : 'Clean',
    };
  }
  if (pct <= 85) {
    return {
      color: 'amber',
      status_label: lang === 'it' ? 'Attenzione' : 'Warning',
    };
  }
  return {
    color: 'red',
    status_label: lang === 'it' ? 'Satura' : 'Full',
  };
}

function readTailUtf8(filePath, maxBytes = TRANSCRIPT_TAIL_BYTES) {
  let fd = -1;
  try {
    fd = openSync(filePath, 'r');
    const st = fstatSync(fd);
    if (!st || st.size <= 0) return '';
    const readLen = Math.min(st.size, maxBytes);
    const startPos = st.size - readLen;
    const buf = Buffer.allocUnsafe(readLen);
    let offset = 0;
    while (offset < readLen) {
      const n = readSync(fd, buf, offset, readLen - offset, startPos + offset);
      if (n <= 0) break;
      offset += n;
    }
    let text = buf.subarray(0, offset).toString('utf-8');
    if (startPos > 0) {
      const firstNl = text.indexOf('\n');
      text = firstNl >= 0 ? text.slice(firstNl + 1) : '';
    }
    return text;
  } catch {
    return '';
  } finally {
    if (fd >= 0) {
      try {
        closeSync(fd);
      } catch {
        // Ignore close errors.
      }
    }
  }
}

function extractStepTokens(obj) {
  if (!obj || typeof obj !== 'object') return null;
  const candidates = [obj, obj.usage, obj.token_usage, obj.tokens];
  for (const src of candidates) {
    if (!src || typeof src !== 'object') continue;
    const hasTokenField =
      src.input_tokens !== undefined ||
      src.cache_read_tokens !== undefined ||
      src.output_tokens !== undefined;
    if (!hasTokenField) continue;
    const input = Number(src.input_tokens ?? 0) || 0;
    const cacheRead = Number(src.cache_read_tokens ?? 0) || 0;
    const output = Number(src.output_tokens ?? 0) || 0;
    const total = input + cacheRead + output;
    if (total > 0) return total;
  }
  return null;
}

export function computeTranscriptMemoryPct(chatId, options = {}) {
  const lang = resolveLanguage(options);
  const threshold = Number(options.threshold) > 0 ? Number(options.threshold) : PRACTICAL_TOKEN_THRESHOLD;
  const naLabel = lang === 'it' ? 'N/D' : 'N/A';
  const fallback = {
    available: false,
    pct: 0,
    tokens: 0,
    color: 'green',
    status_label: naLabel,
    text: `0% ${naLabel}`,
  };

  if (!isSafeChatSegment(chatId)) return fallback;

  const appDataDir = resolveAppDataDir(options);
  const transcriptPath = join(
    appDataDir,
    'brain',
    chatId.trim(),
    '.system_generated',
    'logs',
    'transcript.jsonl',
  );
  if (!existsSync(transcriptPath)) return fallback;

  const tailText = readTailUtf8(
    transcriptPath,
    Number(options.tailBytes) > 0 ? Number(options.tailBytes) : TRANSCRIPT_TAIL_BYTES,
  );
  if (!tailText) return fallback;

  let latestTokens = null;
  for (const rawLine of tailText.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) continue;
    let parsed;
    try {
      parsed = JSON.parse(line);
    } catch {
      continue;
    }
    if (!parsed || typeof parsed !== 'object') continue;
    if (
      parsed.type === 'CHECKPOINT' ||
      (parsed.type === 'SYSTEM_MESSAGE' &&
        String(parsed.content || '').includes('Resuming from a compaction'))
    ) {
      latestTokens = null;
      continue;
    }
    const stepTokens = extractStepTokens(parsed);
    if (stepTokens !== null) {
      latestTokens = stepTokens;
    }
  }

  if (latestTokens === null) return fallback;

  const rawPct = (latestTokens / threshold) * 100;
  const clamped = Math.min(100, Math.max(0, rawPct));
  const pct = Math.round(clamped * 10) / 10;
  const { color, status_label } = classifyMemoryPct(pct, lang);
  return {
    available: true,
    pct,
    tokens: latestTokens,
    color,
    status_label,
    text: `${Math.round(pct)}% ${status_label}`,
  };
}

function probeFolderIdentity(
  dirPath,
  { homeDir, cacheTtlMs = DEFAULT_CUSTOMS_CACHE_TTL_MS, bypassCache = false, requestProbeCache } = {},
) {
  const expanded = expandHome(dirPath, homeDir);
  if (!expanded) return null;
  const absPath = isAbsolute(expanded) ? expanded : resolve(expanded);
  const realDir = safeRealpath(absPath);

  if (requestProbeCache && requestProbeCache.has(realDir)) {
    return requestProbeCache.get(realDir);
  }

  const now = Date.now();
  if (!bypassCache && cacheTtlMs > 0) {
    const cached = _gitIdentityCache.get(realDir);
    if (cached && now < cached.expiresAt) {
      if (requestProbeCache) requestProbeCache.set(realDir, cached.value);
      return cached.value;
    }
  }

  const exists = existsSync(realDir);
  let gitCommonDir = null;

  if (exists) {
    try {
      const commonOut = execFileSync('git', ['-C', realDir, 'rev-parse', '--git-common-dir'], {
        encoding: 'utf-8',
        timeout: 450,
        stdio: ['ignore', 'pipe', 'ignore'],
      }).trim();
      if (commonOut) {
        gitCommonDir = safeRealpath(resolve(realDir, commonOut));
      }
    } catch {
      gitCommonDir = null;
    }
  }

  const value = {
    realDir,
    folderBasename: basename(realDir) || 'workspace',
    exists,
    gitCommonDir,
  };

  if (cacheTtlMs > 0) {
    _gitIdentityCache.set(realDir, {
      expiresAt: now + cacheTtlMs,
      value,
    });
  }
  if (requestProbeCache) {
    requestProbeCache.set(realDir, value);
  }

  return value;
}

function probeFolderModifiedCount(
  probe,
  { cacheTtlMs = DEFAULT_CUSTOMS_CACHE_TTL_MS, bypassCache = false, requestStatusCache } = {},
) {
  if (!probe || !probe.exists || !probe.gitCommonDir) return 0;
  const statusKey = probe.gitCommonDir || probe.realDir;

  if (requestStatusCache && requestStatusCache.has(statusKey)) {
    return requestStatusCache.get(statusKey);
  }

  const now = Date.now();
  if (!bypassCache && cacheTtlMs > 0) {
    const cached = _gitStatusCache.get(statusKey);
    if (cached && now < cached.expiresAt) {
      if (requestStatusCache) requestStatusCache.set(statusKey, cached.value);
      return cached.value;
    }
  }

  let modifiedFiles = 0;
  try {
    const statusOut = execFileSync('git', ['-C', probe.realDir, 'status', '--porcelain'], {
      encoding: 'utf-8',
      timeout: 800,
      stdio: ['ignore', 'pipe', 'ignore'],
    });
    modifiedFiles = statusOut
      .split(/\r?\n/)
      .filter((ln) => ln.trim().length > 0).length;
  } catch {
    modifiedFiles = 0;
  }

  if (cacheTtlMs > 0) {
    _gitStatusCache.set(statusKey, {
      expiresAt: now + cacheTtlMs,
      value: modifiedFiles,
    });
  }
  if (requestStatusCache) {
    requestStatusCache.set(statusKey, modifiedFiles);
  }

  return modifiedFiles;
}

function collectTreeCandidateDirs(tree) {
  if (!tree || typeof tree !== 'object') return [];
  const rawList = [];
  if (tree.workspace_path) rawList.push(tree.workspace_path);
  if (Array.isArray(tree.prod_paths)) rawList.push(...tree.prod_paths);
  if (tree.environments && typeof tree.environments === 'object') {
    if (Array.isArray(tree.environments.prod_paths)) rawList.push(...tree.environments.prod_paths);
    if (tree.environments.dev_path) rawList.push(tree.environments.dev_path);
    if (tree.environments.staging_path) rawList.push(tree.environments.staging_path);
    if (tree.environments.prod_path) rawList.push(tree.environments.prod_path);
  }
  const seen = new Set();
  const out = [];
  for (const item of rawList) {
    const s = String(item || '').trim();
    if (!s || seen.has(s)) continue;
    seen.add(s);
    out.push(s);
  }
  return out;
}

function foldersOverlap(probeA, probeB) {
  if (!probeA || !probeB) return false;
  if (probeA.gitCommonDir && probeB.gitCommonDir && probeA.gitCommonDir === probeB.gitCommonDir) {
    return true;
  }
  const a = probeA.realDir;
  const b = probeB.realDir;
  if (!a || !b) return false;
  return a === b || a.startsWith(b + sep) || b.startsWith(a + sep);
}

export function computeCustomsStatus({
  entityTrees = [],
  allActiveTrees = [],
  language = 'it',
  homeDir = homedir(),
  cacheTtlMs = DEFAULT_CUSTOMS_CACHE_TTL_MS,
  bypassCache = false,
  requestProbeCache = new Map(),
  requestStatusCache = new Map(),
} = {}) {
  const activeEntityTrees = entityTrees.filter((t) => isTreeActive(t));
  const myProbes = [];
  const myRootIds = new Set();

  for (const tree of activeEntityTrees) {
    const rid = String(tree.root_chat_id || '').trim();
    if (rid) myRootIds.add(rid);
    for (const dir of collectTreeCandidateDirs(tree)) {
      const probe = probeFolderIdentity(dir, {
        homeDir,
        cacheTtlMs,
        bypassCache,
        requestProbeCache,
      });
      if (probe) myProbes.push({ tree, probe });
    }
  }

  const conflictsMap = new Map();
  let sharedRepoCount = 0;

  for (const otherTree of allActiveTrees) {
    if (!isTreeActive(otherTree)) continue;
    const otherRootId = String(otherTree.root_chat_id || '').trim();
    if (!otherRootId || myRootIds.has(otherRootId)) continue;

    for (const otherDir of collectTreeCandidateDirs(otherTree)) {
      const otherProbe = probeFolderIdentity(otherDir, {
        homeDir,
        cacheTtlMs,
        bypassCache,
        requestProbeCache,
      });
      if (!otherProbe) continue;

      const sharedWithMe = myProbes.some(({ probe }) => foldersOverlap(probe, otherProbe));
      if (!sharedWithMe) continue;

      sharedRepoCount += 1;
      const modifiedFiles = probeFolderModifiedCount(otherProbe, {
        cacheTtlMs,
        bypassCache,
        requestStatusCache,
      });
      if (modifiedFiles > 0) {
        const repoKey = otherProbe.gitCommonDir || otherProbe.realDir;
        const dedupKey = `${otherRootId}::${repoKey}`;
        if (!conflictsMap.has(dedupKey)) {
          conflictsMap.set(dedupKey, {
            other_root_id: otherRootId,
            other_entity_id: String(otherTree.entity_id || ''),
            project_title: String(otherTree.project_title || otherProbe.folderBasename || 'Project'),
            folder_basename: otherProbe.folderBasename,
            modified_files: modifiedFiles,
            _repo_key: repoKey,
          });
        }
      }
    }
  }

  const rawConflicts = [...conflictsMap.values()];
  const modifiedByRepo = new Map();
  for (const c of rawConflicts) {
    const prev = modifiedByRepo.get(c._repo_key) || 0;
    if (c.modified_files > prev) modifiedByRepo.set(c._repo_key, c.modified_files);
  }
  const totalModifiedFiles = [...modifiedByRepo.values()].reduce((acc, n) => acc + n, 0);
  const conflicts = rawConflicts.map(({ _repo_key, ...clean }) => clean);

  if (conflicts.length > 0) {
    const lead = conflicts[0];
    const extraCount = conflicts.length - 1;
    if (language === 'it') {
      const fileWord = lead.modified_files === 1 ? 'file attivo' : 'file attivi';
      const extraNote = extraCount > 0 ? ` (+${extraCount} altro progetto condiviso)` : '';
      return {
        status: 'warn',
        total_modified_files: totalModifiedFiles,
        shared_repos: sharedRepoCount,
        conflicts,
        title: 'Dogana Multi-Cartella: Attenzione File Occupati',
        sub: `Il progetto ${lead.project_title}${extraNote} ha ${lead.modified_files} ${fileWord} nella cartella condivisa ${lead.folder_basename}. Scrittura protetta contro sovrascritture.`,
        voice: `Attenzione Dogana multi-cartella: il progetto ${lead.project_title} ha ${lead.modified_files} ${fileWord} sulla cartella condivisa ${lead.folder_basename}. Controllo collisioni attivo.`,
      };
    }
    const fileWordEn = lead.modified_files === 1 ? 'modified file' : 'modified files';
    const extraNoteEn = extraCount > 0 ? ` (+${extraCount} other shared project)` : '';
    return {
      status: 'warn',
      total_modified_files: totalModifiedFiles,
      shared_repos: sharedRepoCount,
      conflicts,
      title: 'Multi-Folder Customs: Shared Repo Activity',
      sub: `Project ${lead.project_title}${extraNoteEn} currently has ${lead.modified_files} ${fileWordEn} in shared folder ${lead.folder_basename}. Write collision guard is active.`,
      voice: `Multi-folder customs warning: project ${lead.project_title} has ${lead.modified_files} ${fileWordEn} in shared folder ${lead.folder_basename}. Collision protection is active.`,
    };
  }

  if (language === 'it') {
    return {
      status: 'ok',
      total_modified_files: 0,
      shared_repos: sharedRepoCount,
      conflicts: [],
      title: 'Dogana Multi-Cartella: Via Libera Totale',
      sub: 'Nessun altro progetto attivo ha modifiche aperte sulle cartelle usate da queste Regie.',
      voice: 'Dogana verde su tutte le cartelle: nessun altro progetto attivo sta modificando file condivisi con queste Regie.',
    };
  }
  return {
    status: 'ok',
    total_modified_files: 0,
    shared_repos: sharedRepoCount,
    conflicts: [],
    title: 'Multi-Folder Customs: All Clear',
    sub: 'No other active project has uncommitted edits in the folders used by these Orchestrators.',
    voice: 'Multi-folder customs all clear: no other active project is editing files shared with these Orchestrators.',
  };
}

function isTreeActive(tree) {
  if (!tree || typeof tree !== 'object') return false;
  const st = String(tree.status || 'ACTIVE').trim().toUpperCase();
  return ACTIVE_TREE_STATUSES.has(st);
}

function isTreeVisibleInEntity(tree) {
  if (!tree || typeof tree !== 'object') return false;
  const st = String(tree.status || 'ACTIVE').trim().toUpperCase();
  return st !== 'CLOSED' && st !== 'ARCHIVED';
}

function normalizeDictOrList(raw, idField) {
  const out = {};
  if (Array.isArray(raw)) {
    for (const item of raw) {
      if (!item || typeof item !== 'object') continue;
      const id = String(item[idField] || item.id || '').trim();
      if (id && !FORBIDDEN_PROTO_KEYS.has(id)) {
        out[id] = { ...item, [idField]: id };
      }
    }
    return out;
  }
  if (raw && typeof raw === 'object') {
    for (const [k, item] of Object.entries(raw)) {
      if (!item || typeof item !== 'object' || FORBIDDEN_PROTO_KEYS.has(k)) continue;
      const id = String(item[idField] || k).trim();
      if (id && !FORBIDDEN_PROTO_KEYS.has(id)) {
        out[id] = { ...item, [idField]: id };
      }
    }
  }
  return out;
}

function gateDefaults(gateKey, lang) {
  if (gateKey === 'deploy') {
    return lang === 'it'
      ? {
          title: 'Cancello Pubblicazione Live',
          subLocked: 'Bloccato finché non verifichi in locale e dai la conferma',
          subUnlocked: 'Autorizzato per il rilascio controllato',
          voiceLocked:
            'Il cancello di pubblicazione online è bloccato: nessuna Regia può pubblicare modifiche live senza la tua conferma.',
          voiceUnlocked:
            'Cancello di pubblicazione autorizzato: la Regia tecnica può procedere col rilascio controllato.',
        }
      : {
          title: 'Live Deployment Gate',
          subLocked: 'Locked until local verification and human approval',
          subUnlocked: 'Authorized for controlled live release',
          voiceLocked:
            'The live deployment gate is locked: no Orchestrator can push live changes without your approval.',
          voiceUnlocked:
            'Live deployment gate authorized: the technical Orchestrator may proceed with controlled release.',
        };
  }
  if (gateKey === 'spend') {
    return lang === 'it'
      ? {
          title: 'Cancello Crediti e API Esterne',
          subLocked: 'Bloccato: zero spese API esterne senza preventivo approvato',
          subUnlocked: 'Autorizzato dopo verifica del saldo disponibile',
          voiceLocked:
            'Cancello spese bloccato: nessuna Regia o stanza figlia può consumare crediti esterni a pagamento senza il tuo sblocco.',
          voiceUnlocked: 'Cancello spese autorizzato per la generazione approvata.',
        }
      : {
          title: 'External API & Spend Gate',
          subLocked: 'Locked: zero paid external API spend without an approved quote',
          subUnlocked: 'Authorized after balance verification',
          voiceLocked:
            'The external spend gate is locked: no Orchestrator or child room can consume paid external credits without your unlock.',
          voiceUnlocked: 'External spend gate authorized for the approved operation.',
        };
  }
  if (gateKey === 'client_comm') {
    return lang === 'it'
      ? {
          title: 'Cancello Comunicazioni Esterne',
          subLocked: 'Bloccato: solo bozze locali, nessun invio diretto',
          subUnlocked: 'Autorizzato per la comunicazione confermata',
          voiceLocked:
            'Cancello comunicazioni bloccato: gli agenti possono preparare solo bozze senza inviare comunicazioni esterne.',
          voiceUnlocked: 'Cancello comunicazioni autorizzato per il messaggio confermato.',
        }
      : {
          title: 'External Communications Gate',
          subLocked: 'Locked: local drafts only, no direct outbound sending',
          subUnlocked: 'Authorized for confirmed outbound communication',
          voiceLocked:
            'The external communications gate is locked: agents may prepare local drafts only without sending outbound messages.',
          voiceUnlocked: 'External communications gate authorized for confirmed sending.',
        };
  }
  const cleanKey = String(gateKey || 'gate').replace(/[_-]+/g, ' ');
  return lang === 'it'
    ? {
        title: `Cancello ${cleanKey}`,
        subLocked: 'Bloccato in attesa di conferma umana',
        subUnlocked: 'Autorizzato manualmente',
        voiceLocked: `Il cancello ${cleanKey} è bloccato in attesa della tua conferma.`,
        voiceUnlocked: `Il cancello ${cleanKey} è stato autorizzato.`,
      }
    : {
        title: `Gate: ${cleanKey}`,
        subLocked: 'Locked pending human approval',
        subUnlocked: 'Authorized by human operator',
        voiceLocked: `The ${cleanKey} gate is locked pending your confirmation.`,
        voiceUnlocked: `The ${cleanKey} gate is now authorized.`,
      };
}

function normalizeEntityGates(rawGates, lang, { editable = true } = {}) {
  const src = rawGates && typeof rawGates === 'object' && !Array.isArray(rawGates) ? rawGates : {};
  const keys = [];
  for (const k of DEFAULT_GATE_ORDER) {
    if (Object.prototype.hasOwnProperty.call(src, k)) keys.push(k);
  }
  for (const k of Object.keys(src)) {
    if (!FORBIDDEN_PROTO_KEYS.has(k) && !keys.includes(k)) keys.push(k);
  }
  if (keys.length === 0 && editable) {
    keys.push(...DEFAULT_GATE_ORDER);
  }

  const normalizedMap = {};
  const gatesList = [];

  const defaultGenericNotes = new Set([
    'Locked by default (human approval required)',
    'Gate locked',
    'Approved by human',
    'Locked via Company Director panel',
    'Approved via Company Director panel',
  ]);

  for (const key of keys) {
    const raw = src[key];
    const def = gateDefaults(key, lang);
    const isObj = raw && typeof raw === 'object' && !Array.isArray(raw);
    const locked = typeof raw === 'boolean' ? raw : isObj ? raw.locked !== false : true;
    const customNote =
      isObj && typeof raw.note === 'string' && raw.note.trim() && !defaultGenericNotes.has(raw.note.trim())
        ? raw.note.trim()
        : '';
    const title = String((isObj && (raw.title || raw.label)) || def.title);
    const subLocked = String(
      (isObj && (raw.sub_locked || raw.reason_locked || (locked && (raw.reason || customNote)))) || def.subLocked,
    );
    const subUnlocked = String(
      (isObj && (raw.sub_unlocked || raw.reason_unlocked || (!locked && (raw.reason || customNote)))) ||
        def.subUnlocked,
    );
    const voiceLocked = String((isObj && raw.voice_locked) || def.voiceLocked);
    const voiceUnlocked = String((isObj && raw.voice_unlocked) || def.voiceUnlocked);
    const updatedAt = String((isObj && raw.updated_at) || '');

    const item = {
      key,
      title,
      locked,
      editable,
      sub_locked: subLocked,
      sub_unlocked: subUnlocked,
      voice_locked: voiceLocked,
      voice_unlocked: voiceUnlocked,
      updated_at: updatedAt,
    };
    normalizedMap[key] = item;
    gatesList.push(item);
  }

  return { gates: normalizedMap, gates_list: gatesList };
}

function buildRegiaCard(tree, nodesMap, options) {
  const lang = options.language;
  const rootChatId = String(tree.root_chat_id || '').trim();
  const activeRegiaId = String(tree.active_regia_id || rootChatId).trim();
  const regiaNode = nodesMap[activeRegiaId] || nodesMap[rootChatId] || {};
  const name = String(
    tree.display_title ||
      tree.project_title ||
      regiaNode.title ||
      regiaNode.project_name ||
      (lang === 'it' ? 'Regia Attiva' : 'Active Orchestrator'),
  ).trim();

  const rawWs = String(tree.workspace_path || regiaNode.workspace_path || '').trim();
  const folderBasename = rawWs ? basename(rawWs.replace(/[\\/]+$/, '')) || 'workspace' : 'workspace';
  const folderLabel = lang === 'it' ? `Cartella: ${folderBasename}` : `Folder: ${folderBasename}`;

  const status = String(tree.status || regiaNode.status || 'ACTIVE').trim().toUpperCase();
  const nodeStatus = String(regiaNode.status || status || 'ACTIVE').trim().toUpperCase();
  const pausedByHold = Boolean(regiaNode?.director_hold?.paused);
  const pauseReason = String(regiaNode?.director_hold?.reason || '').trim();
  const waitingHuman = status === 'WAITING_HUMAN' || nodeStatus === 'WAITING_HUMAN';
  const isPaused = pausedByHold || status === 'PAUSED' || status === 'DORMANT';
  const memory = computeTranscriptMemoryPct(activeRegiaId, options);

  if (isPaused && !memory.available) {
    memory.status_label = lang === 'it' ? 'In pausa' : 'Paused';
    memory.text = `0% ${memory.status_label}`;
  } else if (isPaused) {
    memory.text = `${Math.round(memory.pct)}% ${lang === 'it' ? 'In pausa' : 'Paused'}`;
  }

  const activeChildren = [];
  for (const node of Object.values(nodesMap)) {
    if (!node || typeof node !== 'object') continue;
    if (String(node.root_chat_id || '') !== rootChatId) continue;
    const nodeChatId = String(node.chat_id || '');
    if (nodeChatId === activeRegiaId || nodeChatId === rootChatId) continue;
    if (node.role === 'regia' || node.role === 'orchestrator') continue;
    const nStatus = String(node.status || '').toUpperCase();
    if (ACTIVE_NODE_STATUSES.has(nStatus) || Boolean(node?.director_hold?.paused)) {
      activeChildren.push(node);
    }
  }
  activeChildren.sort((a, b) => String(a.chat_id || '').localeCompare(String(b.chat_id || '')));

  const children = activeChildren.map((child) => {
    const cId = String(child.chat_id || '').trim();
    const cStatus = String(child.status || 'ACTIVE').trim().toUpperCase();
    const cDirectHold = Boolean(child?.director_hold?.paused);
    const cPaused = isPaused || cDirectHold || cStatus === 'PAUSED' || cStatus === 'DORMANT';
    const cPauseReason = String(child?.director_hold?.reason || (isPaused ? pauseReason : '')).trim();
    const cWaiting = cStatus === 'WAITING_HUMAN';
    const cMem = computeTranscriptMemoryPct(cId, options);
    const cRole = String(child.role || 'figlio').trim();
    const cTitle = String(child.title || child.short_title || child.domain || cId.slice(0, 8)).trim();
    const cPct = Math.round(cMem.pct);
    const cStateWord = lang === 'it'
      ? (cPaused ? 'in pausa' : cWaiting ? 'in attesa conferma' : 'attivo')
      : (cPaused ? 'paused' : cWaiting ? 'waiting approval' : 'active');
    const cVoice =
      lang === 'it'
        ? `${cTitle}, stato ${cStateWord}, memoria al ${cPct} per cento.`
        : `${cTitle}, status ${cStateWord}, memory at ${cPct} percent.`;
    return {
      chat_id: cId,
      parent_chat_id: String(child.parent_chat_id || activeRegiaId).trim(),
      role: cRole,
      title: cTitle,
      status: cStatus,
      paused: cPaused,
      pause_reason: cPauseReason,
      waiting_human: cWaiting,
      memory: cMem,
      link: cId ? `conversation://${cId}` : '',
      voice: cVoice,
    };
  });

  let dot = 'green';
  if (isPaused) {
    dot = 'blue';
  } else if (memory.color === 'red' || status === 'BLOCKED') {
    dot = 'red';
  } else if (memory.color === 'amber' || waitingHuman) {
    dot = 'amber';
  }

  const childLabels = activeChildren
    .slice(0, 3)
    .map((c) => String(c.short_title || c.domain || c.title || '').trim())
    .filter(Boolean);

  let workersLabel;
  if (isPaused) {
    workersLabel = lang === 'it' ? 'Ferma in pausa a consumo zero' : 'Paused at zero token drain';
  } else if (activeChildren.length === 0) {
    workersLabel =
      lang === 'it'
        ? 'Regia attiva pronta (nessuna stanza figlia aperta)'
        : 'Orchestrator ready (no active child rooms)';
  } else if (lang === 'it') {
    const noun = activeChildren.length === 1 ? 'stanza God Mode attiva' : 'stanze God Mode attive';
    const suffix = childLabels.length ? `: ${childLabels.join(', ')}` : '';
    workersLabel = `${activeChildren.length} ${noun}${suffix}`;
  } else {
    const noun = activeChildren.length === 1 ? 'active God Mode room' : 'active God Mode rooms';
    const suffix = childLabels.length ? `: ${childLabels.join(', ')}` : '';
    workersLabel = `${activeChildren.length} ${noun}${suffix}`;
  }

  const pctRounded = Math.round(memory.pct);
  const voice =
    lang === 'it'
      ? `${name} sulla cartella ${folderBasename}, memoria al ${pctRounded} per cento (${memory.status_label}). ${workersLabel}.`
      : `${name} on folder ${folderBasename}, context memory at ${pctRounded} percent (${memory.status_label}). ${workersLabel}.`;

  return {
    root_chat_id: rootChatId,
    chat_id: activeRegiaId,
    name,
    status,
    paused: isPaused,
    pause_reason: pauseReason,
    waiting_human: waitingHuman,
    folder_basename: folderBasename,
    folder_label: folderLabel,
    link: activeRegiaId ? `conversation://${activeRegiaId}` : '',
    memory,
    dot,
    active_children_count: activeChildren.length,
    children,
    workers_label: workersLabel,
    voice,
  };
}

function resolveFriendlyTreeName(chatOrRootId, treesMap, nodesMap) {
  const id = String(chatOrRootId || '').trim();
  if (!id) return '';
  if (treesMap[id]) {
    return String(treesMap[id].project_title || treesMap[id].display_title || id.slice(0, 8));
  }
  const node = nodesMap[id];
  if (node) {
    const rTree = treesMap[node.root_chat_id];
    if (rTree && rTree.project_title) return String(rTree.project_title);
    if (node.title) return String(node.title);
  }
  return id.slice(0, 8);
}

function buildConvoyCard(convoy, treesMap, nodesMap, lang) {
  const rawTitle = String(convoy.title || convoy.name || convoy.subject || convoy.convoy_id || 'Convoy').trim();
  const prefixIt = 'Pacco Tracciato: ';
  const prefixEn = 'Tracked Convoy: ';
  let title = rawTitle;
  if (lang === 'it' && !/^pacco\b/i.test(rawTitle)) {
    title = `${prefixIt}${rawTitle}`;
  } else if (lang === 'en' && !/^tracked\b/i.test(rawTitle)) {
    title = `${prefixEn}${rawTitle}`;
  }

  const fromId =
    convoy.from_root_id ||
    convoy.from_regia_id ||
    convoy.source_root_id ||
    convoy.from_chat_id ||
    convoy.from_tree_id ||
    '';
  const toId =
    convoy.to_root_id ||
    convoy.to_regia_id ||
    convoy.target_root_id ||
    convoy.to_chat_id ||
    convoy.to_tree_id ||
    '';
  const fromName = resolveFriendlyTreeName(fromId, treesMap, nodesMap);
  const toName = resolveFriendlyTreeName(toId, treesMap, nodesMap);
  const status = String(convoy.status || 'OPEN').trim().toUpperCase();

  let step = String(convoy.step || convoy.step_note || convoy.summary || convoy.description || '').trim();
  if (!step) {
    if (fromName && toName) {
      step = `${fromName} -> ${toName} (${status})`;
    } else {
      step = status;
    }
  } else if (fromName && toName && !step.includes('->')) {
    step = `${fromName} -> ${toName}: ${step}`;
  }

  const voice =
    String(convoy.voice || '').trim() ||
    (lang === 'it'
      ? `${title}. Stato attuale: ${step}.`
      : `${title}. Current route: ${step}.`);

  return {
    convoy_id: String(convoy.convoy_id || convoy.id || ''),
    status,
    title,
    step,
    voice,
  };
}

function buildSingleEntityView({
  entity,
  entityTrees,
  entityConvoys,
  allActiveTrees,
  treesMap,
  nodesMap,
  isVirtual = false,
  options,
}) {
  const lang = options.language;
  const entityId = String(entity.entity_id);
  const entityName = String(
    entity.entity_name || entity.name || (lang === 'it' ? 'Regie Attive' : 'Active Orchestrators'),
  ).trim();
  const isolationTier = String(entity.isolation_tier || (isVirtual ? 'standalone' : 'strict')).trim();

  const regie = entityTrees.map((t) => buildRegiaCard(t, nodesMap, options));
  const uniqueFolders = new Set(regie.map((r) => r.folder_basename).filter(Boolean));
  const regieCount = regie.length;
  const folderCount = uniqueFolders.size;

  let tabMeta;
  if (lang === 'it') {
    const rNoun = regieCount === 1 ? 'Regia' : 'Regie';
    if (folderCount > 1) {
      tabMeta = `${regieCount} ${rNoun} su ${folderCount} cartelle`;
    } else {
      tabMeta = `${regieCount} ${rNoun} ${regieCount === 1 ? 'isolata' : 'isolate'}`;
    }
  } else {
    const rNoun = regieCount === 1 ? 'Orchestrator' : 'Orchestrators';
    if (folderCount > 1) {
      tabMeta = `${regieCount} ${rNoun} on ${folderCount} folders`;
    } else {
      tabMeta = `${regieCount} isolated ${rNoun}`;
    }
  }

  const directorChatId = String(entity.director_chat_id || '').trim();
  const directorMemory = directorChatId
    ? computeTranscriptMemoryPct(directorChatId, options)
    : {
        available: false,
        pct: 0,
        tokens: 0,
        color: 'green',
        status_label: lang === 'it' ? 'Leggera' : 'Light',
        text: lang === 'it' ? '0% Leggera' : '0% Light',
      };

  const missionGoal =
    String(entity.mission_goal || entity.goal || '').trim() ||
    (isVirtual
      ? lang === 'it'
        ? 'Regie attive senza Director dedicato: usa director-init per raggrupparle sotto una Azienda o Prodotto.'
        : 'Active Orchestrators without a dedicated Director: run director-init to group them under an Entity.'
      : lang === 'it'
        ? 'Coordinamento attivo tra le Regie di questa entità con isolamento Zero-Leak.'
        : 'Active coordination across this entity with strict Zero-Leak isolation.');

  const directorName = isVirtual
    ? lang === 'it'
      ? 'Vista Regie Autonome'
      : 'Standalone Orchestrators View'
    : `Director ${entityName}`;

  const directorVoice =
    lang === 'it'
      ? `${directorName}. ${missionGoal} Memoria Context Window al ${Math.round(directorMemory.pct)} per cento.`
      : `${directorName}. ${missionGoal} Context Window memory at ${Math.round(directorMemory.pct)} percent.`;

  const convoys = entityConvoys.map((c) => buildConvoyCard(c, treesMap, nodesMap, lang));
  const { gates, gates_list } = normalizeEntityGates(entity.gates, lang, { editable: !isVirtual });

  const customs = computeCustomsStatus({
    entityTrees,
    allActiveTrees,
    language: lang,
    homeDir: options.homeDir || homedir(),
    cacheTtlMs: options.cacheTtlMs ?? DEFAULT_CUSTOMS_CACHE_TTL_MS,
    bypassCache: Boolean(options.bypassCache),
    requestProbeCache: options.requestProbeCache,
    requestStatusCache: options.requestStatusCache,
  });

  const activeChildrenTotal = regie.reduce((acc, r) => acc + r.active_children_count, 0);
  const lockedGatesCount = gates_list.filter((g) => g.locked).length;

  const decisions_queue = [];
  const pausedChatIds = new Set();
  for (const r of regie) {
    const rNode = nodesMap[r.chat_id] || nodesMap[r.root_chat_id] || {};
    if (r.paused && r.chat_id) pausedChatIds.add(r.chat_id);
    if (r.waiting_human) {
      const reason = String(rNode?.needs_human?.reason || '').trim() ||
        (lang === 'it' ? 'In attesa di conferma umana (SÌ per approvare, NO per mettere in pausa).' : 'Waiting for human approval (YES to approve, NO to pause).');
      decisions_queue.push({
        id: `waiting:${r.chat_id}`,
        kind: 'waiting_human',
        chat_id: r.chat_id,
        entity_id: entityId,
        gate_key: '',
        title: r.name,
        summary: reason,
        voice: lang === 'it' ? `${r.name} chiede conferma: ${reason}` : `${r.name} needs approval: ${reason}`,
      });
    } else if (r.paused) {
      if (rNode?.director_hold?.queue_dismissed !== true) {
        const sum = r.pause_reason || (lang === 'it' ? 'Regia in pausa da Company Director.' : 'Orchestrator paused by Company Director.');
        decisions_queue.push({
          id: `paused:${r.chat_id}`,
          kind: 'paused_chat',
          chat_id: r.chat_id,
          entity_id: entityId,
          gate_key: '',
          title: r.name,
          summary: sum,
          voice: lang === 'it' ? `${r.name} è in pausa: ${sum}` : `${r.name} is paused: ${sum}`,
        });
      }
    }
    for (const c of r.children || []) {
      const cNode = nodesMap[c.chat_id] || {};
      if (c.paused && c.chat_id) pausedChatIds.add(c.chat_id);
      if (c.waiting_human) {
        const cReason = String(cNode?.needs_human?.reason || '').trim() ||
          (lang === 'it' ? 'Stanza figlia in attesa di conferma.' : 'Child room waiting for human approval.');
        decisions_queue.push({
          id: `waiting:${c.chat_id}`,
          kind: 'waiting_human',
          chat_id: c.chat_id,
          entity_id: entityId,
          gate_key: '',
          title: c.title,
          summary: cReason,
          voice: lang === 'it' ? `${c.title} chiede conferma: ${cReason}` : `${c.title} needs approval: ${cReason}`,
        });
      } else if (c.paused && !r.paused) {
        if (cNode?.director_hold?.queue_dismissed !== true) {
          const cSum = c.pause_reason || (lang === 'it' ? 'Stanza figlia in pausa da Company Director.' : 'Child room paused by Company Director.');
          decisions_queue.push({
            id: `paused:${c.chat_id}`,
            kind: 'paused_chat',
            chat_id: c.chat_id,
            entity_id: entityId,
            gate_key: '',
            title: c.title,
            summary: cSum,
            voice: lang === 'it' ? `${c.title} è in pausa: ${cSum}` : `${c.title} is paused: ${cSum}`,
          });
        }
      }
    }
  }

  for (const g of gates_list) {
    if (g.locked && g.editable !== false) {
      const rawGate =
        entity.gates && typeof entity.gates === 'object' && !Array.isArray(entity.gates)
          ? entity.gates[g.key]
          : null;
      if (rawGate && typeof rawGate === 'object' && rawGate.queue_dismissed === true) {
        continue;
      }
      decisions_queue.push({
        id: `gate:${entityId}:${g.key}`,
        kind: 'locked_gate',
        chat_id: '',
        entity_id: entityId,
        gate_key: g.key,
        title: g.title,
        summary: g.sub_locked,
        voice: g.voice_locked,
      });
    }
  }

  if (customs.status === 'warn') {
    const ack = entity.customs_ack && typeof entity.customs_ack === 'object' ? entity.customs_ack : null;
    const isAcked = Boolean(ack?.acknowledged === true);
    const ackModFiles = Number(ack?.modified_files);
    const curModFiles = Number(customs.total_modified_files);
    const isDismissed = isAcked && (ackModFiles < 0 || ackModFiles === curModFiles);
    if (!isDismissed) {
      decisions_queue.push({
        id: `customs:${entityId}`,
        kind: 'customs_warn',
        chat_id: '',
        entity_id: entityId,
        gate_key: '',
        modified_files: customs.total_modified_files,
        title: customs.title,
        summary: customs.sub,
        voice: customs.voice,
      });
    }
  }

  const rawRollups = entity.rollups && typeof entity.rollups === 'object' ? entity.rollups : {};
  const rollups = {
    ...rawRollups,
    regie_count: regieCount,
    folders_count: folderCount,
    active_children_count: activeChildrenTotal,
    convoys_count: convoys.length,
    locked_gates_count: lockedGatesCount,
    paused_count: pausedChatIds.size,
    pending_decisions_count: decisions_queue.length,
  };

  const welcomeTitle = lang === 'it' ? `Vista ${entityName}` : `${entityName} View`;
  const welcomeVoice =
    lang === 'it'
      ? `Vista isolata ${entityName}: ${regieCount} ${regieCount === 1 ? 'Regia collegata' : 'Regie collegate'} con muro Zero-Leak attivo.`
      : `Isolated view for ${entityName}: ${regieCount} linked ${regieCount === 1 ? 'Orchestrator' : 'Orchestrators'} with Zero-Leak boundary active.`;

  return {
    entity_id: entityId,
    entity_name: entityName,
    isolation_tier: isolationTier,
    is_virtual: isVirtual,
    tab_meta: tabMeta,
    welcome_title: welcomeTitle,
    welcome_voice: welcomeVoice,
    mission_goal: missionGoal,
    director_chat_id: directorChatId,
    director: {
      chat_id: directorChatId,
      link: directorChatId ? `conversation://${directorChatId}` : '',
      name: directorName,
      goal: missionGoal,
      memory: directorMemory,
      voice: directorVoice,
    },
    regie,
    convoys,
    gates,
    gates_list,
    decisions_queue,
    rollups,
    customs,
  };
}

export function buildDirectorSnapshot(options = {}) {
  const language = resolveLanguage(options);
  const runtimeDir = resolveRuntimeDir(options);
  const appDataDir = resolveAppDataDir(options);
  const registryPath = join(runtimeDir, 'registry.json');
  const requestProbeCache = new Map();
  const requestStatusCache = new Map();
  const enrichedOpts = {
    ...options,
    language,
    runtimeDir,
    appDataDir,
    requestProbeCache,
    requestStatusCache,
  };

  const reg = readJsonObjectSafe(registryPath) || {};
  const entitiesMap = normalizeDictOrList(reg.entities, 'entity_id');
  const convoysMap = normalizeDictOrList(reg.convoys, 'convoy_id');
  const treesMap = normalizeDictOrList(reg.trees, 'root_chat_id');
  const nodesMap = normalizeDictOrList(reg.nodes, 'chat_id');

  const allTrees = Object.values(treesMap);
  const allActiveTrees = allTrees.filter((t) => isTreeActive(t));
  const claimedRoots = new Set();

  const entityIds = Object.keys(entitiesMap);
  const entityTreeBuckets = new Map();

  for (const entityId of entityIds) {
    const ent = entitiesMap[entityId];
    const bucket = [];
    const seenRoot = new Set();

    const explicitRoots = Array.isArray(ent.regia_roots) ? ent.regia_roots : [];
    for (const rootIdRaw of explicitRoots) {
      const rootId = String(rootIdRaw || '').trim();
      if (!rootId || seenRoot.has(rootId)) continue;
      const t = treesMap[rootId];
      if (t && isTreeVisibleInEntity(t)) {
        const tEnt = String(t.entity_id || '').trim();
        if (!tEnt || tEnt === entityId) {
          seenRoot.add(rootId);
          claimedRoots.add(rootId);
          bucket.push(t);
        }
      }
    }

    for (const t of allTrees) {
      const rootId = String(t.root_chat_id || '').trim();
      if (!rootId || seenRoot.has(rootId) || !isTreeVisibleInEntity(t)) continue;
      if (String(t.entity_id || '').trim() === entityId) {
        seenRoot.add(rootId);
        claimedRoots.add(rootId);
        bucket.push(t);
      }
    }

    entityTreeBuckets.set(entityId, bucket);
  }

  const allConvoys = Object.values(convoysMap);
  const entityViews = [];

  for (const entityId of entityIds) {
    const ent = entitiesMap[entityId];
    const bucketTrees = entityTreeBuckets.get(entityId) || [];
    const bucketRootSet = new Set(bucketTrees.map((t) => String(t.root_chat_id || '')));
    const bucketRegiaSet = new Set(
      bucketTrees.flatMap((t) => [String(t.root_chat_id || ''), String(t.active_regia_id || '')]).filter(Boolean),
    );

    const entityConvoys = allConvoys.filter((c) => {
      if (String(c.status || '').trim().toUpperCase() === 'CLOSED') return false;
      const cEnt = String(c.entity_id || '').trim();
      if (cEnt) return cEnt === entityId;
      const endpoints = [
        c.from_root_id,
        c.to_root_id,
        c.from_regia_id,
        c.to_regia_id,
        c.source_root_id,
        c.target_root_id,
        c.from_tree_id,
        c.to_tree_id,
      ]
        .map((x) => String(x || '').trim())
        .filter(Boolean);
      return (
        endpoints.length > 0 &&
        endpoints.every((ep) => bucketRootSet.has(ep) || bucketRegiaSet.has(ep))
      );
    });

    entityViews.push(
      buildSingleEntityView({
        entity: ent,
        entityTrees: bucketTrees,
        entityConvoys,
        allActiveTrees,
        treesMap,
        nodesMap,
        isVirtual: false,
        options: enrichedOpts,
      }),
    );
  }

  // Backward-compatible fallback for ACTIVE trees without an entity_id (or when entities is empty).
  const standaloneTrees = allActiveTrees.filter((t) => {
    const rootId = String(t.root_chat_id || '').trim();
    const entId = String(t.entity_id || '').trim();
    if (claimedRoots.has(rootId)) return false;
    if (entId && entitiesMap[entId]) return false;
    return !entId;
  });

  if (standaloneTrees.length > 0) {
    const standaloneRootSet = new Set(standaloneTrees.map((t) => String(t.root_chat_id || '')));
    const standaloneConvoys = allConvoys.filter((c) => {
      if (String(c.status || '').trim().toUpperCase() === 'CLOSED') return false;
      if (String(c.entity_id || '').trim()) return false;
      const fromId = String(
        c.from_root_id || c.from_regia_id || c.source_root_id || c.from_tree_id || '',
      ).trim();
      const toId = String(
        c.to_root_id || c.to_regia_id || c.target_root_id || c.to_tree_id || '',
      ).trim();
      return standaloneRootSet.has(fromId) || standaloneRootSet.has(toId);
    });

    entityViews.push(
      buildSingleEntityView({
        entity: {
          entity_id: 'active-standalone',
          entity_name: language === 'it' ? 'Regie Attive' : 'Active Orchestrators',
          isolation_tier: 'standalone',
          gates: {},
        },
        entityTrees: standaloneTrees,
        entityConvoys: standaloneConvoys,
        allActiveTrees,
        treesMap,
        nodesMap,
        isVirtual: true,
        options: enrichedOpts,
      }),
    );
  }

  const convId = String(options.conversationId || '').trim();
  let activeEntityId = entityViews[0]?.entity_id || null;
  if (convId) {
    const node = nodesMap[convId];
    const nodeRoot = node ? String(node.root_chat_id || '') : '';
    const matched = entityViews.find(
      (ev) =>
        ev.director_chat_id === convId ||
        ev.regie.some(
          (r) => r.chat_id === convId || r.root_chat_id === convId || (nodeRoot && r.root_chat_id === nodeRoot),
        ),
    );
    if (matched) activeEntityId = matched.entity_id;
  }

  return {
    version: '2.1.0',
    language,
    updated_at: String(reg.updated_at || ''),
    active_entity_id: activeEntityId,
    entities: entityViews,
  };
}

function writeRegistryAtomic(registryPath, reg) {
  mkdirSync(dirname(registryPath), { recursive: true });
  const tmpPath = `${registryPath}.tmp.${process.pid}`;
  const serialized = `${JSON.stringify(reg, null, 2)}\n`;
  let fd = -1;
  try {
    fd = openSync(tmpPath, 'w', 0o600);
    writeSync(fd, serialized, 0, 'utf-8');
    fsyncSync(fd);
    closeSync(fd);
    fd = -1;
    renameSync(tmpPath, registryPath);
    return { ok: true };
  } catch (err) {
    if (fd >= 0) {
      try {
        closeSync(fd);
      } catch {
        // Ignore close errors.
      }
    }
    try {
      if (existsSync(tmpPath)) unlinkSync(tmpPath);
    } catch {
      // Ignore cleanup errors.
    }
    return { ok: false, error: String(err && err.message ? err.message : err) };
  }
}

function findRegistryEntity(reg, entityId) {
  if (!reg || !reg.entities || typeof reg.entities !== 'object') return null;
  if (Array.isArray(reg.entities)) {
    return reg.entities.find((e) => e && String(e.entity_id || '') === entityId) || null;
  }
  if (Object.prototype.hasOwnProperty.call(reg.entities, entityId)) {
    return reg.entities[entityId];
  }
  return null;
}

function resolveRegistryNode(reg, rawChatId) {
  const cid = String(rawChatId || '').trim();
  if (!cid || FORBIDDEN_PROTO_KEYS.has(cid)) return null;
  const nodes = reg && reg.nodes && typeof reg.nodes === 'object' && !Array.isArray(reg.nodes) ? reg.nodes : null;
  const trees = reg && reg.trees && typeof reg.trees === 'object' && !Array.isArray(reg.trees) ? reg.trees : null;

  if (trees && Object.prototype.hasOwnProperty.call(trees, cid)) {
    const tObj = trees[cid];
    if (tObj && typeof tObj === 'object') {
      const activeId = String(tObj.active_regia_id || cid).trim();
      if (nodes && Object.prototype.hasOwnProperty.call(nodes, cid) && nodes[cid] && typeof nodes[cid] === 'object') {
        const st = String(nodes[cid].status || '').toUpperCase();
        if (st !== 'DONE' && st !== 'ARCHIVED') {
          return { chatId: cid, node: nodes[cid] };
        }
      }
      if (
        activeId &&
        !FORBIDDEN_PROTO_KEYS.has(activeId) &&
        nodes &&
        Object.prototype.hasOwnProperty.call(nodes, activeId) &&
        nodes[activeId] &&
        typeof nodes[activeId] === 'object'
      ) {
        return { chatId: activeId, node: nodes[activeId] };
      }
    }
  }

  if (nodes && Object.prototype.hasOwnProperty.call(nodes, cid) && nodes[cid] && typeof nodes[cid] === 'object') {
    return { chatId: cid, node: nodes[cid] };
  }
  return null;
}

export function toggleEntityGate(options = {}) {
  const entityId = String(options.entityId || '').trim();
  const gateKey = String(options.gateKey || '').trim();
  if (
    !entityId ||
    !gateKey ||
    FORBIDDEN_PROTO_KEYS.has(entityId) ||
    FORBIDDEN_PROTO_KEYS.has(gateKey)
  ) {
    return { ok: false, error: 'Invalid entityId or gateKey' };
  }

  const runtimeDir = resolveRuntimeDir(options);
  const registryPath = join(runtimeDir, 'registry.json');
  const reg = readJsonObjectSafe(registryPath);
  if (!reg || !reg.entities || typeof reg.entities !== 'object') {
    return { ok: false, error: 'Registry or entities map not found' };
  }

  const targetEntity = findRegistryEntity(reg, entityId);
  if (!targetEntity || typeof targetEntity !== 'object') {
    return { ok: false, error: `Entity '${entityId}' not found` };
  }

  if (!targetEntity.gates || typeof targetEntity.gates !== 'object' || Array.isArray(targetEntity.gates)) {
    targetEntity.gates = {};
  }

  const curGate = targetEntity.gates[gateKey];
  const prevLocked =
    typeof curGate === 'boolean'
      ? curGate
      : curGate && typeof curGate === 'object'
        ? curGate.locked !== false
        : true;
  const nextLocked = !prevLocked;
  const nowIso = new Date().toISOString();

  if (curGate && typeof curGate === 'object' && !Array.isArray(curGate)) {
    curGate.locked = nextLocked;
    curGate.queue_dismissed = false;
    curGate.note = nextLocked ? 'Locked via Company Director panel' : 'Approved via Company Director panel';
    curGate.updated_at = nowIso;
  } else {
    targetEntity.gates[gateKey] = {
      locked: nextLocked,
      queue_dismissed: false,
      note: nextLocked ? 'Locked via Company Director panel' : 'Approved via Company Director panel',
      updated_at: nowIso,
    };
  }

  targetEntity.updated_at = nowIso;
  reg.updated_at = nowIso;

  const wr = writeRegistryAtomic(registryPath, reg);
  if (!wr.ok) return wr;

  return {
    ok: true,
    entity_id: entityId,
    gate_key: gateKey,
    locked: nextLocked,
    updated_at: nowIso,
  };
}

export function setChatHold(options = {}) {
  const rawChatId = String(options.chatId || '').trim();
  if (!rawChatId || FORBIDDEN_PROTO_KEYS.has(rawChatId)) {
    return { ok: false, error: 'Invalid chatId' };
  }
  const paused = Boolean(options.paused);
  const reason = paused ? String(options.reason || '').trim() : '';

  const runtimeDir = resolveRuntimeDir(options);
  const registryPath = join(runtimeDir, 'registry.json');
  const reg = readJsonObjectSafe(registryPath);
  if (!reg) {
    return { ok: false, error: 'Registry not found' };
  }

  const resolved = resolveRegistryNode(reg, rawChatId);
  if (!resolved) {
    return { ok: false, error: `Chat '${rawChatId}' not found` };
  }

  const nowIso = new Date().toISOString();
  resolved.node.director_hold = {
    paused,
    reason,
    queue_dismissed: false,
    updated_at: nowIso,
  };
  resolved.node.updated_at = nowIso;
  reg.updated_at = nowIso;

  const wr = writeRegistryAtomic(registryPath, reg);
  if (!wr.ok) return wr;

  return {
    ok: true,
    chat_id: resolved.chatId,
    paused,
    reason,
    updated_at: nowIso,
  };
}

export function applyDirectorDecision(options = {}) {
  const rawChatId = String(options.chatId || '').trim();
  const entityId = String(options.entityId || '').trim();
  const gateKey = String(options.gateKey || '').trim();
  const kind = String(options.kind || '').trim();
  const decision = String(options.decision || '').trim().toLowerCase();
  const note = String(options.note || '').trim();

  if (decision !== 'approve' && decision !== 'reject') {
    return { ok: false, error: 'Invalid decision: expected approve or reject' };
  }
  if (
    (rawChatId && FORBIDDEN_PROTO_KEYS.has(rawChatId)) ||
    (entityId && FORBIDDEN_PROTO_KEYS.has(entityId)) ||
    (gateKey && FORBIDDEN_PROTO_KEYS.has(gateKey))
  ) {
    return { ok: false, error: 'Invalid identifier' };
  }

  const runtimeDir = resolveRuntimeDir(options);
  const registryPath = join(runtimeDir, 'registry.json');
  const reg = readJsonObjectSafe(registryPath);
  if (!reg) {
    return { ok: false, error: 'Registry not found' };
  }

  const nowIso = new Date().toISOString();

  if (kind === 'customs_warn' && entityId && !rawChatId && !gateKey) {
    const targetEntity = findRegistryEntity(reg, entityId);
    if (!targetEntity || typeof targetEntity !== 'object') {
      return { ok: false, error: `Entity '${entityId}' not found` };
    }
    const rawModFiles = options.modifiedFiles ?? options.modified_files;
    const hasModFiles =
      rawModFiles !== undefined &&
      rawModFiles !== null &&
      String(rawModFiles).trim() !== '' &&
      Number.isFinite(Number(rawModFiles));
    const modFilesNum = hasModFiles ? Number(rawModFiles) : -1;

    targetEntity.customs_ack = {
      acknowledged: true,
      modified_files: modFilesNum,
      updated_at: nowIso,
    };
    targetEntity.last_director_decision = {
      decision,
      kind: 'customs_warn',
      modified_files: modFilesNum,
      note,
      updated_at: nowIso,
    };
    targetEntity.updated_at = nowIso;
    reg.updated_at = nowIso;

    if (decision === 'approve') {
      const wr = writeRegistryAtomic(registryPath, reg);
      if (!wr.ok) return wr;
      return {
        ok: true,
        entity_id: entityId,
        kind: 'customs_warn',
        decision: 'approve',
        acknowledged: true,
        modified_files: modFilesNum,
        updated_at: nowIso,
      };
    }

    const pausedChatIds = [];
    const candidateRootIds = new Set();
    const explicitRoots = Array.isArray(targetEntity.regia_roots) ? targetEntity.regia_roots : [];
    for (const rIdRaw of explicitRoots) {
      const rId = String(rIdRaw || '').trim();
      if (rId && !FORBIDDEN_PROTO_KEYS.has(rId)) {
        candidateRootIds.add(rId);
      }
    }
    const trees = reg.trees && typeof reg.trees === 'object' && !Array.isArray(reg.trees) ? reg.trees : {};
    for (const [tKey, tVal] of Object.entries(trees)) {
      if (!tVal || typeof tVal !== 'object' || FORBIDDEN_PROTO_KEYS.has(tKey)) continue;
      const tEnt = String(tVal.entity_id || '').trim();
      const tStatus = String(tVal.status || 'ACTIVE').trim().toUpperCase();
      if (tEnt === entityId && tStatus !== 'CLOSED' && tStatus !== 'ARCHIVED') {
        const rootId = String(tVal.root_chat_id || tKey).trim();
        if (rootId && !FORBIDDEN_PROTO_KEYS.has(rootId)) {
          candidateRootIds.add(rootId);
        }
      }
    }

    for (const candId of candidateRootIds) {
      const tObj = trees[candId];
      if (tObj && typeof tObj === 'object') {
        const tEnt = String(tObj.entity_id || '').trim();
        const tStatus = String(tObj.status || 'ACTIVE').trim().toUpperCase();
        if ((tEnt && tEnt !== entityId) || tStatus === 'CLOSED' || tStatus === 'ARCHIVED') {
          continue;
        }
      }
      const resolvedRegia = resolveRegistryNode(reg, candId);
      if (!resolvedRegia || !resolvedRegia.node) continue;
      const rNode = resolvedRegia.node;
      const nStatus = String(rNode.status || 'ACTIVE').trim().toUpperCase();
      if (nStatus === 'DONE' || nStatus === 'ARCHIVED' || nStatus === 'CLOSED') continue;
      const alreadyPaused =
        Boolean(rNode?.director_hold?.paused) || nStatus === 'PAUSED' || nStatus === 'DORMANT';
      if (!alreadyPaused) {
        rNode.director_hold = {
          paused: true,
          reason: note || 'Paused on Customs warning (NO)',
          queue_dismissed: true,
          updated_at: nowIso,
        };
        rNode.updated_at = nowIso;
        pausedChatIds.push(resolvedRegia.chatId);
      }
    }

    const wr = writeRegistryAtomic(registryPath, reg);
    if (!wr.ok) return wr;
    return {
      ok: true,
      entity_id: entityId,
      kind: 'customs_warn',
      decision: 'reject',
      paused_chat_ids: pausedChatIds,
      acknowledged: true,
      modified_files: modFilesNum,
      updated_at: nowIso,
    };
  }

  if (gateKey && entityId && !rawChatId) {
    const targetEntity = findRegistryEntity(reg, entityId);
    if (!targetEntity || typeof targetEntity !== 'object') {
      return { ok: false, error: `Entity '${entityId}' not found` };
    }
    if (!targetEntity.gates || typeof targetEntity.gates !== 'object' || Array.isArray(targetEntity.gates)) {
      targetEntity.gates = {};
    }
    const nextLocked = decision === 'reject';
    const queueDismissed = decision === 'reject';
    const curGate = targetEntity.gates[gateKey];
    const gateNote = note || (nextLocked ? 'Locked via Company Director panel' : 'Approved via Company Director panel');
    if (curGate && typeof curGate === 'object' && !Array.isArray(curGate)) {
      curGate.locked = nextLocked;
      curGate.queue_dismissed = queueDismissed;
      curGate.note = gateNote;
      curGate.updated_at = nowIso;
    } else {
      targetEntity.gates[gateKey] = {
        locked: nextLocked,
        queue_dismissed: queueDismissed,
        note: gateNote,
        updated_at: nowIso,
      };
    }
    targetEntity.last_director_decision = {
      decision,
      gate_key: gateKey,
      note,
      updated_at: nowIso,
    };
    targetEntity.updated_at = nowIso;
    reg.updated_at = nowIso;

    const wr = writeRegistryAtomic(registryPath, reg);
    if (!wr.ok) return wr;
    return {
      ok: true,
      entity_id: entityId,
      kind: kind || 'locked_gate',
      gate_key: gateKey,
      decision,
      locked: nextLocked,
      queue_dismissed: queueDismissed,
      note,
      updated_at: nowIso,
    };
  }

  if (!rawChatId) {
    return { ok: false, error: 'Missing chatId or entityId/gateKey' };
  }

  const resolved = resolveRegistryNode(reg, rawChatId);
  if (!resolved) {
    return { ok: false, error: `Chat '${rawChatId}' not found` };
  }

  const node = resolved.node;
  if (decision === 'approve') {
    node.director_hold = {
      paused: false,
      reason: '',
      queue_dismissed: false,
      updated_at: nowIso,
    };
    if (String(node.status || '').toUpperCase() === 'WAITING_HUMAN') {
      node.status = 'ACTIVE';
    }
    if (node.needs_human && typeof node.needs_human === 'object') {
      node.needs_human.ack = true;
      node.needs_human.acked_at = nowIso;
      node.needs_human.acked_ts = Date.now() / 1000;
    }
  } else {
    const wasPaused =
      Boolean(node?.director_hold?.paused) ||
      kind === 'paused_chat' ||
      String(node.status || '').toUpperCase() === 'PAUSED';
    if (wasPaused) {
      node.director_hold = {
        ...(node.director_hold && typeof node.director_hold === 'object' ? node.director_hold : {}),
        paused: true,
        queue_dismissed: true,
        updated_at: nowIso,
      };
    } else {
      node.director_hold = {
        paused: true,
        reason: note || 'Paused by Director (NO)',
        queue_dismissed: false,
        updated_at: nowIso,
      };
      if (String(node.status || '').toUpperCase() === 'WAITING_HUMAN') {
        node.status = 'ACTIVE';
      }
      if (node.needs_human && typeof node.needs_human === 'object') {
        node.needs_human.ack = true;
        node.needs_human.acked_at = nowIso;
        node.needs_human.acked_ts = Date.now() / 1000;
      }
    }
  }

  node.last_director_decision = {
    decision,
    note,
    updated_at: nowIso,
  };
  node.updated_at = nowIso;
  reg.updated_at = nowIso;

  const wr = writeRegistryAtomic(registryPath, reg);
  if (!wr.ok) return wr;

  return {
    ok: true,
    chat_id: resolved.chatId,
    decision,
    paused: Boolean(node.director_hold.paused),
    queue_dismissed: Boolean(node.director_hold.queue_dismissed),
    status: String(node.status || 'ACTIVE'),
    note,
    updated_at: nowIso,
  };
}

function parseCliArgs(argv) {
  const args = { _: [] };
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (token.startsWith('--')) {
      const key = token.slice(2);
      const next = argv[i + 1];
      if (next !== undefined && !next.startsWith('--')) {
        args[key] = next;
        i += 1;
      } else {
        args[key] = 'true';
      }
    } else {
      args._.push(token);
    }
  }
  return args;
}

if (process.argv[1] && basename(process.argv[1]) === 'data_loader.mjs') {
  const cli = parseCliArgs(process.argv.slice(2));
  const cmd = cli._[0] || 'snapshot';
  const commonOpts = {
    runtimeDir: cli['runtime-dir'],
    appDataDir: cli['appdata-dir'],
    localConfigPath: cli['local-config'],
    language: cli.lang,
    conversationId: cli['conversation-id'],
    bypassCache: cli['bypass-cache'] === 'true',
  };

  if (cmd === 'toggle-gate') {
    const result = toggleEntityGate({
      ...commonOpts,
      entityId: cli.entity,
      gateKey: cli.gate,
    });
    process.stdout.write(`${JSON.stringify(result)}\n`);
    process.exit(result.ok ? 0 : 1);
  } else if (cmd === 'chat-hold') {
    const rawPaused = String(cli.paused ?? 'true').trim().toLowerCase();
    const paused = rawPaused !== 'false' && rawPaused !== '0' && rawPaused !== 'no';
    const result = setChatHold({
      ...commonOpts,
      chatId: cli.chat || cli['chat-id'],
      paused,
      reason: cli.reason || '',
    });
    process.stdout.write(`${JSON.stringify(result)}\n`);
    process.exit(result.ok ? 0 : 1);
  } else if (cmd === 'decision') {
    const result = applyDirectorDecision({
      ...commonOpts,
      chatId: cli.chat || cli['chat-id'] || '',
      entityId: cli.entity || cli['entity-id'] || '',
      gateKey: cli.gate || cli['gate-key'] || '',
      kind: cli.kind || '',
      modifiedFiles: cli['modified-files'] ?? cli.modifiedFiles,
      decision: cli.decision || '',
      note: cli.note || '',
    });
    process.stdout.write(`${JSON.stringify(result)}\n`);
    process.exit(result.ok ? 0 : 1);
  } else if (cmd === 'memory') {
    const result = computeTranscriptMemoryPct(cli.chat || '', commonOpts);
    process.stdout.write(`${JSON.stringify(result)}\n`);
  } else {
    const snap = buildDirectorSnapshot(commonOpts);
    process.stdout.write(`${JSON.stringify(snap)}\n`);
  }
}
