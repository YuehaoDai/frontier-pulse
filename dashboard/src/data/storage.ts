const SNAPSHOT_KEY_PREFIX = "frontier-pulse.snapshot.v1.";
// Cap individual stored items well under browser 5 MiB UTF-16 quota (~1 MiB UTF-16 per key).
const MAX_STORED_ITEM_CHARS = 524_288;

export function browserStorage(): Storage | null {
  try { return window.localStorage; } catch { return null; }
}

export function readStored(storage: Storage | null, key: string): unknown {
  try { return JSON.parse(storage?.getItem(key) ?? "null"); } catch { return null; }
}

function safeRemove(storage: Storage, key: string) {
  try { storage.removeItem(key); } catch { /* Ignore blocked storage removal. */ }
}

function evictSnapshotCaches(storage: Storage, exceptKey?: string) {
  try {
    const keys: string[] = [];
    for (let index = 0; index < storage.length; index += 1) {
      const candidate = storage.key(index);
      if (candidate && candidate.startsWith(SNAPSHOT_KEY_PREFIX) && candidate !== exceptKey) {
        keys.push(candidate);
      }
    }
    for (const candidate of keys) safeRemove(storage, candidate);
  } catch { /* Ignore blocked key enumeration. */ }
}

export function writeStored(storage: Storage | null, key: string, value: unknown): boolean {
  if (!storage) return false;
  let serialized: string;
  try {
    serialized = JSON.stringify(value);
  } catch {
    return false;
  }
  if (serialized.length > MAX_STORED_ITEM_CHARS) {
    safeRemove(storage, key);
    return false;
  }
  try {
    storage.setItem(key, serialized);
    return true;
  } catch {
    // Never leave a stale entry trapped under `key` when quota is exceeded.
    safeRemove(storage, key);
    evictSnapshotCaches(storage, key);
    try {
      storage.setItem(key, serialized);
      return true;
    } catch {
      safeRemove(storage, key);
      return false;
    }
  }
}
