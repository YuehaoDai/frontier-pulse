import { readStored, writeStored } from "./data/storage.ts";
import { statuses } from "./taxonomy.ts";
import type { ArsenalStatus } from "./taxonomy.ts";

export function isArsenalStatus(value: unknown): value is ArsenalStatus {
  return typeof value === "string" && Object.hasOwn(statuses, value);
}

export class Arsenal {
  private readonly session = new Map<string, ArsenalStatus>();
  constructor(private readonly storage: Storage | null, private readonly now: () => number) {}

  get(domain: string, tool: string): ArsenalStatus {
    const key = this.key(domain, tool);
    const local = this.session.get(key);
    if (local) return local;
    const entry = readStored(this.storage, key);
    if (entry && typeof entry === "object" && "status" in entry && isArsenalStatus(entry.status)) return entry.status;
    return "to_try";
  }

  set(domain: string, tool: string, status: ArsenalStatus) {
    const key = this.key(domain, tool);
    this.session.set(key, status);
    return writeStored(this.storage, key, {
      domain, tool_id: tool, status, updated_at: new Date(this.now()).toISOString(),
    });
  }

  private key(domain: string, tool: string) {
    return "frontier-pulse.arsenal.v1." + domain + "." + tool;
  }
}
