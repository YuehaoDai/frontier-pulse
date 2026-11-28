import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { inspectData, stageData } from "../scripts/publish-data.ts";
import { fixture, modules } from "./fixtures.ts";

let directory: string | undefined;
async function temp() {
  directory = await mkdtemp(join(tmpdir(), "frontier-pulse-pages-"));
  return directory;
}

async function put(root: string, rel: string, value: unknown) {
  const path = join(root, rel);
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, JSON.stringify(value) + "\n");
}

async function publication(root: string) {
  const sample = fixture();
  await put(root, "manifest.json", sample.manifest);
  await writeFile(join(root, "archive-index.json"), JSON.stringify({ schema_version: 1, domains: {} }, null, 2) + "\n");
  for (const name of modules) {
    await put(root, sample.entry.modules[name].path, sample.files[name]);
    await put(root, name + "/latest.json", sample.files[name]);
  }
  return sample;
}

afterEach(async () => {
  if (directory) await rm(directory, { recursive: true, force: true });
  directory = undefined;
});

describe("Pages publication", () => {
  it("keeps the built-in data byte for byte when the archive branch has no manifest", async () => {
    const root = await temp();
    const source = join(root, "source");
    const destination = join(root, "public", "data");
    await mkdir(source);
    await publication(destination);
    const before = await readFile(join(destination, "manifest.json"));
    expect(await stageData(source, destination)).toMatchObject({ bootstrap: true });
    expect(await readFile(join(destination, "manifest.json"))).toEqual(before);
  });

  it("validates before replacing the data root and omits unrelated artifacts", async () => {
    const root = await temp();
    const source = join(root, "source");
    const destination = join(root, "public", "data");
    await publication(destination);
    const sample = await publication(source);
    await put(source, "private-debug.json", { mark: "excluded" });
    await put(source, "archives/ai/2026-11-28/manifest.json", sample.manifest);
    await put(destination, "obsolete.json", {});
    const result = await stageData(source, destination);
    expect(result).toMatchObject({ bootstrap: false, domainCount: 1 });
    const index = JSON.parse(await readFile(join(destination, "archive-index.json"), "utf8"));
    expect(index.domains).toEqual({ ai: ["2026-11-28"] });
    await expect(readFile(join(destination, "private-debug.json"))).rejects.toMatchObject({ code: "ENOENT" });
    await expect(readFile(join(destination, "obsolete.json"))).rejects.toMatchObject({ code: "ENOENT" });
  });

  it("stages valid live data when a fresh worktree has no live-data parent directory", async () => {
    const root = await temp();
    const source = join(root, "source");
    const destination = join(root, ".frontier-pulse", "live-data");
    await publication(source);
    await expect(stageData(source, destination)).resolves.toMatchObject({ bootstrap: false, snapshotCount: 4 });
    expect(await readFile(join(destination, "manifest.json"))).toEqual(await readFile(join(source, "manifest.json")));
  });

  it("rejects alias differences and preserves the existing site data", async () => {
    const root = await temp();
    const source = join(root, "source");
    const destination = join(root, "public", "data");
    await publication(destination);
    const sample = await publication(source);
    await put(source, "extensions/latest.json", { ...sample.files.extensions, snapshot_id: "wrong" });
    const before = await readFile(join(destination, "manifest.json"));
    await expect(stageData(source, destination)).rejects.toThrow(/latest.json.*字节/);
    expect(await readFile(join(destination, "manifest.json"))).toEqual(before);
  });

  it("rejects unsafe source URLs from the public artifact", async () => {
    const root = await temp();
    const sample = await publication(root);
    sample.entry.source_health[0].source_url = "http://example.com";
    await put(root, "manifest.json", sample.manifest);
    await expect(inspectData(root)).rejects.toThrow(/公开 HTTPS/);
  });

  it("accepts a valid index with Windows line endings", async () => {
    const root = await temp();
    await publication(root);
    const index = join(root, "archive-index.json");
    const original = await readFile(index, "utf8");
    await writeFile(index, original.replaceAll("\n", "\r\n"));
    await expect(inspectData(root)).resolves.toMatchObject({ snapshotCount: 4 });
  });
});
