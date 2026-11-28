export function browserStorage(): Storage | null {
  try { return window.localStorage; } catch { return null; }
}

export function readStored(storage: Storage | null, key: string): unknown {
  try { return JSON.parse(storage?.getItem(key) ?? "null"); } catch { return null; }
}

export function writeStored(storage: Storage | null, key: string, value: unknown): boolean {
  if (!storage) return false;
  try { storage.setItem(key, JSON.stringify(value)); return true; } catch { return false; }
}
