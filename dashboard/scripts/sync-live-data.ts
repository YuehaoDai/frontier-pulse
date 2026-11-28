import { execFileSync } from "node:child_process";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { stageData } from "./publish-data.ts";

const repoRoot = resolve(fileURLToPath(new URL("../..", import.meta.url)));
const liveDataDir = join(repoRoot, ".frontier-pulse", "live-data");
const sourceRef = process.argv[2] || "origin/data";

function runGit(args: string[], allowFailure = false): boolean {
  try {
    execFileSync("git", args, { cwd: repoRoot, stdio: "pipe" });
    return true;
  } catch (error) {
    if (allowFailure) return false;
    throw error;
  }
}

async function main() {
  if (sourceRef === "origin/data") {
    runGit(["fetch", "origin", "data"], true);
  }
  if (!runGit(["rev-parse", "--verify", sourceRef], true)) {
    console.log("No local or remote data branch found; dashboard will use built-in snapshot.");
    return;
  }
  const scratch = await mkdtemp(join(tmpdir(), "fp-live-sync-"));
  const tarPath = join(scratch, "data.tar");
  const extractDir = join(scratch, "extracted");
  try {
    execFileSync("git", ["archive", "--format=tar", "-o", tarPath, sourceRef], {
      cwd: repoRoot,
      stdio: "pipe",
    });
    await mkdir(extractDir, { recursive: true });
    execFileSync("tar", ["-xf", tarPath, "-C", extractDir], { stdio: "pipe" });
    const result = await stageData(extractDir, liveDataDir);
    if (result.bootstrap) {
      console.log("Data branch has no manifest.json yet; dashboard will use built-in snapshot.");
    } else {
      console.log(
        `Synced live data (${sourceRef}) -> .frontier-pulse/live-data: ` +
          `${result.domainCount} domains, ${result.snapshotCount} snapshots.`,
      );
    }
  } finally {
    await rm(scratch, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(error instanceof Error ? error.message : String(error));
  process.exitCode = 1;
});
