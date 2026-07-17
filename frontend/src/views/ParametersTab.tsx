// Parameters: the flow's tunable slots. What you see depends on your level —
// Guided shows only the essential (level: guided) knobs with teaching notes.

import { useExpertise } from "../expertise";
import type { FlowDef, ParamSpec, RecipeDef, SlotValue } from "../types";

function ParamInput({
  name,
  spec,
  value,
  onChange,
}: {
  name: string;
  spec: ParamSpec;
  value: SlotValue;
  onChange: (v: SlotValue) => void;
}) {
  const current = value ?? spec.default;
  if (spec.type === "enum") {
    return (
      <select value={String(current ?? "")} onChange={(e) => onChange(e.target.value)}>
        {(spec.values ?? []).map((v) => (
          <option key={v} value={v}>
            {v}
          </option>
        ))}
      </select>
    );
  }
  if (spec.type === "bool") {
    return (
      <input
        type="checkbox"
        checked={Boolean(current)}
        onChange={(e) => onChange(e.target.checked)}
      />
    );
  }
  if (spec.type === "int" || spec.type === "float") {
    return (
      <input
        type="number"
        step={spec.type === "float" ? "any" : 1}
        value={current === null ? "" : Number(current)}
        onChange={(e) =>
          onChange(
            e.target.value === ""
              ? null
              : spec.type === "int"
                ? parseInt(e.target.value, 10)
                : parseFloat(e.target.value),
          )
        }
      />
    );
  }
  return (
    <input
      value={String(current ?? "")}
      placeholder={name}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

export default function ParametersTab({
  flow,
  recipes,
  recipe,
  overrides,
  setOverrides,
}: {
  flow: FlowDef;
  recipes: RecipeDef[];
  recipe: string | null;
  overrides: Record<string, SlotValue>;
  setOverrides: (o: Record<string, SlotValue>) => void;
}) {
  const { level, showsParam } = useExpertise();
  const activeRecipe = recipes.find((r) => r.recipe === recipe) ?? null;
  const entries = Object.entries(flow.params).filter(([, spec]) => showsParam(spec.level));
  const hidden = Object.keys(flow.params).length - entries.length;

  const effective = (name: string, spec: ParamSpec): SlotValue => {
    if (name in overrides) return overrides[name];
    if (activeRecipe && name in activeRecipe.params) return activeRecipe.params[name];
    return spec.default;
  };

  return (
    <div>
      {level === "guided" && (
        <div className="teach">
          <b>What are these?</b> Parameters tune how this stage runs. Sensible defaults are
          already set{activeRecipe ? ` (recipe “${activeRecipe.recipe}”: ${activeRecipe.note ?? ""})` : ""}.
          Anything you change here only affects the script you generate — nothing runs until
          you execute it.
        </div>
      )}
      {activeRecipe && level !== "guided" && (
        <div className="card">
          <h3>Recipe: {activeRecipe.recipe}</h3>
          <div className="dim">{activeRecipe.note}</div>
          <div className="row" style={{ marginTop: 6 }}>
            {Object.entries(activeRecipe.params).map(([k, v]) => (
              <span key={k} className="arg-chip">
                {k} = {String(v)}
              </span>
            ))}
          </div>
        </div>
      )}

      <div className="card">
        <h3>Parameters</h3>
        {entries.map(([name, spec]) => (
          <div className="param-row" key={name}>
            <div>
              <span className="param-name">{name}</span>
              {level !== "guided" && <span className="level-chip">{spec.level}</span>}
            </div>
            <div className="row">
              <ParamInput
                name={name}
                spec={spec}
                value={effective(name, spec)}
                onChange={(v) => setOverrides({ ...overrides, [name]: v })}
              />
              {name in overrides && (
                <button
                  className="mini"
                  title="Remove the local override"
                  onClick={() => {
                    const next = { ...overrides };
                    delete next[name];
                    setOverrides(next);
                  }}
                >
                  reset
                </button>
              )}
            </div>
            <div className="param-doc">{spec.doc}</div>
          </div>
        ))}
        {entries.length === 0 && <div className="dim">No parameters at this level.</div>}
        {hidden > 0 && (
          <div className="dim" style={{ marginTop: 8 }}>
            {hidden} more parameter{hidden > 1 ? "s" : ""} available at Standard/Expert level.
          </div>
        )}
      </div>

      <div className="card">
        <h3>Inputs from the design</h3>
        <dl className="kv">
          {Object.entries(flow.inputs).map(([name, spec]) => (
            <div key={name} style={{ display: "contents" }}>
              <dt>
                {name}
                {spec.required ? " *" : ""}
              </dt>
              <dd>{spec.from}</dd>
            </div>
          ))}
        </dl>
        {level === "guided" && (
          <div className="teach" style={{ marginTop: 10 }}>
            <b>Where do these come from?</b> They're read from <code>design.yaml</code> — the
            single file that describes your design. Edit them under “Design setup”.
          </div>
        )}
      </div>
    </div>
  );
}
