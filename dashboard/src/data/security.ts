const privateSuffix = /(?:^|\.)(?:local|localhost|internal|intranet|lan|home|corp|private|test|invalid|example|onion)$/i;
const sensitiveParameter = /^(?:.*token.*|.*secret.*|.*password.*|passwd|.*credential.*|api[-_]?key|auth(?:orization)?|pair(?:ing)?(?:[-_].*)?|session(?:[-_]?id)?|signature|sig|code|key|x-amz-.*)$/i;
const pairingPath = /(?:^|\/)(?:pair|pairing|device[-_]auth|session[-_]invite)(?:\/|$)/i;

export function publicHttps(value: unknown): string | null {
  if (typeof value !== "string" || !/^https:\/\//i.test(value) || /[\s\\\p{Cc}]/u.test(value)) return null;
  try {
    const url = new URL(value);
    const host = url.hostname.replace(/\.$/, "");
    const fragment = new URLSearchParams(decodeURIComponent(url.hash.slice(1)));
    if (url.username || url.password || !host.includes(".") || privateSuffix.test(host) ||
        /^\d+(?:\.\d+){3}$/.test(host) || pairingPath.test(decodeURIComponent(url.pathname)) ||
        [...url.searchParams.keys(), ...fragment.keys()].some((key) => sensitiveParameter.test(key))) return null;
    return url.href;
  } catch {
    return null;
  }
}

type Install = { command: string; version: string; upstream_url: string | null; verified_at: string };
type InstallRecord = {
  version: string | null;
  install: Install | null;
  security: {
    status: string;
    reviewed_at: string | null;
    reviewed_version: string | null;
    permissions: string[] | null;
    data_access: string[] | null;
    network_targets: string[] | null;
    evidence: { source_url: string | null; kind: string }[];
  };
};

function pinsVersion(command: string, version: string) {
  const pins = new Set([version, version.startsWith("v") ? version.slice(1) : "v" + version]);
  const words = (command.match(/"[^"]*"|'[^']*'|\S+/g) ?? []).map((word) => word.replace(/^["']|["']$/g, ""));
  const packagePin = (word: string) => word.match(/^(?:@[\w.-]+\/)?[\w.-]+(@|==)([^/]+)$/);
  const isPinned = (match: RegExpMatchArray) => pins.has(match[2]) &&
    (match[1] === "==" || !/^v?\d+(?:\.\d+)?$/i.test(match[2]));

  // Install/add can take several operands. Each package must carry the fixed version.
  if (/^(?:(?:npm|pnpm|yarn|bun)\s+(?:i|add|install)|pipx?\s+install|uv\s+(?:pip|tool)\s+install)\s/i.test(command)) {
    const first = words[0].toLowerCase() === "uv" ? 3 : 2;
    const packages = words.slice(first).filter((word) => !word.startsWith("-"));
    return packages.length > 0 && packages.every((word) => {
      const match = packagePin(word);
      return match !== null && isPinned(match);
    });
  }
  const packages = words.map((word) => packagePin(word.replace(/^--(?:package|from)=/, "")))
    .filter((match): match is RegExpMatchArray => match !== null);
  if (packages.length) return packages.every(isPinned);

  const flag = /^gh\s+extension\s+install\s/i.test(command) ? "--pin" :
    /^winget\s+install\s/i.test(command) ? "--version" : null;
  if (flag) {
    const index = words.findIndex((word) => word === flag || word.startsWith(flag + "="));
    return index >= 0 && pins.has(words[index].split("=")[1] ?? words[index + 1]);
  }
  return words.some((word) => {
    const url = publicHttps(word);
    const pin = url && new URL(url).pathname.match(/\/releases\/(?:download|tag)\/([^/]+)(?:\/|$)/)?.[1];
    return !!pin && pins.has(pin);
  });
}

export function installCommand(record: InstallRecord): string | null {
  const { security, install, version } = record;
  if (security.status !== "reviewed" && security.status !== "needs_review") return null;
  if (!install || !version || install.version !== version || !publicHttps(install.upstream_url) ||
      !/^[A-Za-z0-9][A-Za-z0-9.+_-]*$/.test(version) ||
      !/\d/.test(version) || /(?:^|\.)x(?:\.|$)/i.test(version) ||
      /^(?:latest|main|master|head|nightly|stable)(?:[-_.]|$)/i.test(version)) return null;
  if (security.status === "reviewed" && (!security.reviewed_at || security.reviewed_version !== version ||
      security.permissions === null || security.data_access === null || security.network_targets === null ||
      !security.evidence.some((item) => item.kind === "primary" && publicHttps(item.source_url)))) return null;
  const command = install.command.trim();
  return command && !/[\p{Cc}\p{Cf}\u2028\u2029<>&|;$\x60]/u.test(install.command) &&
    pinsVersion(command, version) ? install.command : null;
}
