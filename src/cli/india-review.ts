// SPDX-License-Identifier: Apache-2.0
/** Private, one-shot archive research. No live data providers, session sync or user extensions. */
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { BUILTIN_AGENTS } from "../agents/builtin.generated.js";
import { runAgent } from "../agents/index.js";
import { briefWith, mainPrompt } from "../agents/prompts.js";
import { loadSettings } from "../config/settings.js";
import { AGENT_TOOL, APP_NAME, addUsage, type Usage } from "../contracts/index.js";
import { TurnRuntime } from "../engine/delegation.js";
import { providerOf } from "../models/providers.js";
import { EvidenceStore } from "../tools/evidence-store.js";
import { ToolRegistry } from "../tools/index.js";

const { agent, brief, data } = JSON.parse(readFileSync(0, "utf8"));
const settings = await loadSettings(process.env, {
  flags: { model: "openai-compatible/deepseek-v4.1-flash" },
});
const { model, limits } = settings;
if (
  settings.sync ||
  model?.provider !== "openai-compatible" ||
  new URL(model.baseURL).origin !== "https://opencode.ai" ||
  !model.apiKey
)
  throw new Error("Invalid private research route");
const provider = providerOf(model);
const client = provider.client({ stallMs: limits.modelStallMs });
const sampling = { ...provider.sampling.thinking, thinking: true };
const session = randomUUID();
const signal = AbortSignal.timeout(1800000);
const usage: Usage = { inputTokens: 0, outputTokens: 0 };
const start = Date.now();
let answer = "";
let run = "main";
if (agent === "main") {
  const result = await runAgent(
    {
      name: "main",
      system: mainPrompt({ app: APP_NAME, missing: [], keyAdds: false }),
      tools: [],
      caps: { steps: limits.question.steps },
      sampling,
    },
    briefWith(brief, [JSON.stringify(data)]),
    {
      client,
      signal,
      registry: new ToolRegistry(),
      emit(event) {
        if (event.type === "tool.called") throw new Error("Unexpected tool");
      },
    },
  );
  if (result.status !== "completed") throw new Error("Incomplete synthesis");
  answer = result.answer;
  addUsage(usage, result.usage);
} else {
  const spec = BUILTIN_AGENTS.find((s) => s.name === agent);
  if (!spec) throw new Error("Unknown specialist");
  const evidence = new EvidenceStore();
  const turn = "archive";
  const record = evidence.scope(turn, "main", 0, signal).publish({
    call: "packet",
    tool: "india_archive",
    args: {},
    label: "Verified Indian archive",
    preview: "",
    inputs: [],
    provenance: { source: "Sankhya" },
    payload: data,
  });
  if (!record) throw new Error("Missing archive");
  const runtime = new TurnRuntime({
    session,
    turn,
    main: "main",
    client,
    limits,
    evidence,
    model: { sampling },
    agents: [{ ...spec, tools: [] }],
    skills: [],
    core: [],
    data: [],
    calendar: `Research cutoff: ${data.packet.day} (India).`,
    clock: () => new Date(data.packet.day),
    spentTokens: () => usage.inputTokens + usage.outputTokens,
    emit(id, parent, event) {
      if (parent !== "main" || event.type === "tool.called") throw new Error("Unexpected delegation");
      if (event.type === "agent.started") {
        if (event.agent !== agent || event.model !== client.model) throw new Error("Wrong specialist");
        run = id;
      }
      if (event.type === "model.step.completed") addUsage(usage, event.usage);
      if (event.type === "agent.completed" && run === id) answer = event.report;
    },
  });
  const call = await new ToolRegistry(runtime.tools()).execute(
    {
      callId: session,
      name: AGENT_TOOL,
      args: { agent, title: spec.label, brief, evidence: [record.id] },
    },
    new Set([AGENT_TOOL]),
    { signal, evidence: evidence.scope(turn, "main", 1, signal) },
  );
  if (call.failure || !answer || runtime.runs.length !== 1)
    throw new Error(`Incomplete delegation: ${call.failure}`);
}
console.log(
  JSON.stringify({
    answer,
    trace: {
      session,
      run,
      agent,
      models: [client.model],
      gateway: new URL(model.baseURL).hostname,
      usage,
      duration_ms: Date.now() - start,
    },
  }),
);
