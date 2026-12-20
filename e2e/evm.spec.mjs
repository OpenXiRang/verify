import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync, spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";
import { PlaywrightAgent } from "@midscene/web/playwright";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const SRC = path.join(ROOT, "apps", "evm_http_suite.c");
const CACHE_DIR = path.join(HERE, "cache");

async function startServer(srvBin) {
  const proc = spawn(srvBin, ["--serve", "0"], { stdio: ["ignore", "pipe", "pipe"] });
  const port = await new Promise((resolve, reject) => {
    let buf = "";
    const timer = setTimeout(() => reject(new Error("evm_http_server startup timeout")), 10_000);
    proc.stdout.on("data", (chunk) => {
      buf += chunk.toString("utf-8");
      const m = buf.match(/EVM_HTTP_SERVING port=(\d+)/);
      if (m) {
        clearTimeout(timer);
        resolve(Number(m[1]));
      }
    });
    proc.once("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`evm_http_server exited early with code ${code}: ${buf}`));
    });
  });
  return { proc, url: `http://127.0.0.1:${port}/` };
}

test("black-box user runs EVM transfer and revert flow", async ({ page }) => {
  fs.mkdirSync(CACHE_DIR, { recursive: true });
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "verify_evm_e2e_"));
  const srvBin = path.join(tmpDir, "evm_http_server");
  execFileSync("gcc", ["-O2", "-pthread", SRC, "-o", srvBin], { stdio: "inherit" });

  const { proc, url } = await startServer(srvBin);
  try {
    const errors = [];
    page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
    page.on("console", (m) => {
      if (m.type() === "error") errors.push(`console.error: ${m.text()}`);
    });

    await page.goto(url, { waitUntil: "networkidle", timeout: 30_000 });

    const hasKey = Boolean(process.env.MIDSCENE_MODEL_API_KEY);
    const agent = new PlaywrightAgent(page, {
      cache: {
        id: "verify-evm-dapp",
        cacheDir: CACHE_DIR,
        strategy: hasKey ? "read-write" : "read-only",
      },
      generateReport: false,
      autoPrintReportMsg: false,
    });

    if (hasKey) {
      await agent.aiAssert(
        "The page shows the XiRang EVM Contract Engine card with balances Alice: 1000 | Bob: 0, status READY, a text input field, Transfer and Test Revert buttons, and a blue status bar at the bottom"
      );
    } else {
      await expect(page.getByText("XiRang EVM Contract Engine")).toBeVisible();
      await expect(page.getByText("Alice: 1000 | Bob: 0")).toBeVisible();
    }

    await agent.aiInput("250", "the text input field");
    await agent.aiTap('the "Transfer" button');
    await page.waitForTimeout(400);

    if (hasKey) {
      await agent.aiAssert(
        "The balances updated to Alice: 750 | Bob: 250, the status shows OK, the event log includes LOG3 Transfer, and the bottom bar turned green"
      );
    } else {
      await expect(page.getByText("Alice: 750 | Bob: 250")).toBeVisible();
      await expect(page.getByText("LOG3 Transfer")).toBeVisible();
    }

    await agent.aiTap('the "Test Revert" button');
    await page.waitForTimeout(400);

    if (hasKey) {
      await agent.aiAssert(
        "The status shows REVERTED while the balances remain Alice: 750 | Bob: 250"
      );
    } else {
      await expect(page.getByText("REVERTED")).toBeVisible();
      await expect(page.getByText("Alice: 750 | Bob: 250")).toBeVisible();
    }

    expect(errors).toEqual([]);
  } finally {
    if (!proc.killed) {
      proc.kill("SIGTERM");
      await new Promise((r) => {
        const t = setTimeout(() => {
          if (!proc.killed) proc.kill("SIGKILL");
          r();
        }, 3000);
        proc.once("exit", () => {
          clearTimeout(t);
          r();
        });
      });
    }
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
