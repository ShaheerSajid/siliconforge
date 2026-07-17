// Mapping editor: the tool's commands for this stage, group by group.
// This is "tools are data" made visible:
//   Guided   — read-only: see the real commands your script will use, learn.
//   Standard — edit arguments, toggle commands (with a save confirmation).
//   Expert   — full authoring: keywords, args, add/remove commands, guards.

import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useExpertise } from "../expertise";
import type { CommandSpec, FlowDef, ToolDef } from "../types";

const SLOT_RE = /^\{[A-Za-z_][\w.]*\}$/;

export default function MappingTab({
  stage,
  toolId,
  flow,
  onError,
}: {
  stage: string;
  toolId: string;
  flow: FlowDef;
  onError: (e: string | null) => void;
}) {
  const { level, atLeast } = useExpertise();
  const [tool, setTool] = useState<ToolDef | null>(null);
  const [group, setGroup] = useState<string>(flow.group_order[0]);
  const [dirty, setDirty] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);

  useEffect(() => {
    api
      .tool(toolId)
      .then((t) => {
        setTool(t);
        setDirty(false);
        onError(null);
      })
      .catch((e) => onError(String(e.message ?? e)));
  }, [toolId, onError]);

  const mapping = tool?.stages[stage];
  const commands = useMemo(() => mapping?.groups[group] ?? [], [mapping, group]);
  const editable = atLeast("standard");
  const authoring = atLeast("expert");

  const mutate = (fn: (t: ToolDef) => void) => {
    if (!tool) return;
    const next = structuredClone(tool);
    fn(next);
    setTool(next);
    setDirty(true);
    setSaved(null);
  };

  const save = async () => {
    if (!tool) return;
    if (
      level === "standard" &&
      !window.confirm(
        `Save mapping changes to tools/${tool.tool}.yaml?\n\nThis changes the commands every future script uses for ${tool.display_name}.`,
      )
    )
      return;
    try {
      const res = await api.saveTool(tool.tool, tool);
      setDirty(false);
      setSaved(res.saved);
      onError(null);
    } catch (e: unknown) {
      onError(String((e as Error).message ?? e));
    }
  };

  if (!tool || !mapping)
    return (
      <div className="dim">
        {tool ? `“${tool.display_name}” has no mapping for stage “${stage}” yet.` : "Loading tool…"}
      </div>
    );

  return (
    <div>
      {level === "guided" && (
        <div className="teach">
          <b>What am I looking at?</b> These are the exact {tool.display_name} commands each
          intent group turns into — the same intent runs on other tools with different
          commands. Reading these is how the methodology is learned; editing them unlocks at
          Standard/Expert level.
        </div>
      )}

      <div className="row" style={{ marginBottom: 12 }}>
        <span className="dim">
          Mapping for <b>{tool.display_name}</b> · stage <b>{stage}</b>
        </span>
        <span className="grow" />
        {saved && <span className="dim">saved → {saved}</span>}
        {editable && (
          <button className="primary" disabled={!dirty} onClick={save}>
            Save mapping
          </button>
        )}
      </div>

      <div className="mapping">
        <div className="group-list">
          {flow.group_order.map((g) => (
            <button key={g} className={g === group ? "grp-on" : ""} onClick={() => setGroup(g)}>
              {g}
              <span className="grp-doc">{flow.group_docs[g]}</span>
            </button>
          ))}
        </div>

        <div>
          {flow.knowledge.rationale[group] && (
            <div className="teach">
              <b>Why this group:</b> {flow.knowledge.rationale[group]}
            </div>
          )}

          {commands.map((cmd, ci) => (
            <CommandRow
              key={ci}
              cmd={cmd}
              editable={editable}
              authoring={authoring}
              onChange={(next) =>
                mutate((t) => {
                  t.stages[stage].groups[group][ci] = next;
                })
              }
              onDelete={() =>
                mutate((t) => {
                  t.stages[stage].groups[group].splice(ci, 1);
                })
              }
            />
          ))}
          {commands.length === 0 && (
            <div className="dim">No commands in “{group}” for this tool.</div>
          )}

          {authoring && (
            <button
              className="mini"
              onClick={() =>
                mutate((t) => {
                  const g = t.stages[stage].groups;
                  if (!g[group]) g[group] = [];
                  g[group].push({ cmd: "new_command", args: [], enabled: true });
                })
              }
            >
              + command
            </button>
          )}

          {mapping.raw.length > 0 && (
            <div className="card" style={{ marginTop: 14 }}>
              <h3>Raw escape hatches</h3>
              {mapping.raw.map((r, i) => (
                <div key={i} className="mono dim">
                  {r.before ? `before ${r.before}` : `after ${r.after}`}: {r.lines.join(" ⏎ ")}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function CommandRow({
  cmd,
  editable,
  authoring,
  onChange,
  onDelete,
}: {
  cmd: CommandSpec;
  editable: boolean;
  authoring: boolean;
  onChange: (c: CommandSpec) => void;
  onDelete: () => void;
}) {
  return (
    <div className={`cmd ${cmd.enabled ? "" : "cmd-off"}`}>
      {authoring ? (
        <input
          className="kw-input"
          value={cmd.cmd}
          onChange={(e) => onChange({ ...cmd, cmd: e.target.value })}
        />
      ) : (
        <span className="kw">{cmd.cmd}</span>
      )}

      {cmd.args.map((arg, ai) => (
        <span key={ai} className={`arg-chip ${SLOT_RE.test(String(arg)) ? "slot-ref" : ""}`}>
          {editable ? (
            <input
              value={String(arg)}
              size={Math.max(4, String(arg).length)}
              onChange={(e) => {
                const args = [...cmd.args];
                args[ai] = e.target.value;
                onChange({ ...cmd, args });
              }}
            />
          ) : (
            String(arg)
          )}
          {editable && (
            <button
              className="mini"
              title="Remove argument"
              style={{ border: "none", padding: "0 2px", marginLeft: 2 }}
              onClick={() => {
                const args = cmd.args.filter((_, i) => i !== ai);
                onChange({ ...cmd, args });
              }}
            >
              ×
            </button>
          )}
        </span>
      ))}

      {editable && (
        <button className="mini" onClick={() => onChange({ ...cmd, args: [...cmd.args, ""] })}>
          + arg
        </button>
      )}

      <span className="meta">
        {cmd.foreach && <span className="arg-chip">foreach: {cmd.foreach}</span>}
        {cmd.when && <span className="arg-chip">when: {cmd.when}</span>}
        {editable && (
          <label className="dim" style={{ fontSize: 12 }}>
            <input
              type="checkbox"
              checked={cmd.enabled}
              onChange={(e) => onChange({ ...cmd, enabled: e.target.checked })}
            />{" "}
            on
          </label>
        )}
        {authoring && (
          <button className="mini danger" onClick={onDelete}>
            delete
          </button>
        )}
      </span>

      {cmd.note && <div className="note">ⓘ {cmd.note}</div>}
    </div>
  );
}
