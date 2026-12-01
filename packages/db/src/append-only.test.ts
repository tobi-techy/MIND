import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import path from "node:path";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import { config as loadEnv } from "dotenv";
import { createPool } from "./client.js";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
loadEnv({ path: path.join(repoRoot, ".env") });

const hasDb = Boolean(process.env.DATABASE_URL);

describe("traces append-only guards", { skip: !hasDb }, () => {
  it("rejects UPDATE, DELETE, and TRUNCATE without leaving rows", async () => {
    const pool = createPool();
    const client = await pool.connect();
    const id = randomUUID();

    try {
      await client.query("BEGIN");
      await client.query(
        `
          INSERT INTO traces (id, namespace, agent_id, started_at, ended_at, payload)
          VALUES (
            $1::uuid,
            'agent:test',
            'append-only-test',
            now(),
            now(),
            $2::jsonb
          )
        `,
        [
          id,
          JSON.stringify({
            trace_id: id,
            namespace: "agent:test",
            agent_id: "append-only-test",
            started_at: new Date().toISOString(),
            ended_at: new Date().toISOString(),
            mode: "paper",
            market_snapshot: { coingecko: {} },
            regime_tags: [],
            steps: [],
            actions: [],
          }),
        ],
      );

      await client.query("SAVEPOINT sp_update");
      await assert.rejects(
        () => client.query("UPDATE traces SET agent_id = 'x' WHERE id = $1::uuid", [id]),
        /append-only/,
      );
      await client.query("ROLLBACK TO SAVEPOINT sp_update");

      await client.query("SAVEPOINT sp_delete");
      await assert.rejects(
        () => client.query("DELETE FROM traces WHERE id = $1::uuid", [id]),
        /append-only/,
      );
      await client.query("ROLLBACK TO SAVEPOINT sp_delete");

      await client.query("SAVEPOINT sp_truncate");
      await assert.rejects(() => client.query("TRUNCATE traces"), /append-only/);
      await client.query("ROLLBACK TO SAVEPOINT sp_truncate");

      await client.query("ROLLBACK");
    } finally {
      client.release();
      await pool.end();
    }
  });
});

describe("traces append-only guards (no DATABASE_URL)", { skip: hasDb }, () => {
  it("skips when Postgres is unavailable", () => {
    assert.ok(true, "Set DATABASE_URL and run migrations to exercise append-only triggers");
  });
});
