// Design setup: a form view over design.yaml. Guided users read; Standard+
// edit. The file remains the source of truth — "open in editor" is legitimate.

import { useEffect, useState } from "react";
import { api } from "../api";
import { useExpertise } from "../expertise";

type DesignDoc = {
  design: {
    name: string;
    top: string;
    rtl_language: string;
    rtl_files: string[];
    include_dirs: string[];
    defines: Record<string, string>;
    sdc_files: string[];
    upf_files: string[];
  };
  vars: Record<string, string>;
  libraries: {
    name: string;
    search_paths: string[];
    timing_libs: string[];
    lef_files: string[];
    tech_lef: string | null;
    qrc_tech: string | null;
    ndm_ref_libs: string[];
    tech_file: string | null;
    tluplus_max: string | null;
    tluplus_min: string | null;
    tluplus_map: string | null;
  }[];
  flow: Record<string, { tool: string; recipe: string | null; overrides: Record<string, unknown> }>;
  runs_dir: string;
};

function LinesEditor({
  label,
  values,
  onChange,
  readOnly,
  hint,
}: {
  label: string;
  values: string[];
  onChange: (v: string[]) => void;
  readOnly: boolean;
  hint?: string;
}) {
  return (
    <div style={{ marginBottom: 12 }}>
      <div className="dim" style={{ marginBottom: 4 }}>
        {label} {hint && <span style={{ fontSize: 11.5 }}>({hint})</span>}
      </div>
      <textarea
        rows={Math.max(2, values.length + 1)}
        style={{ width: "100%", fontFamily: "var(--mono)", fontSize: 12.5 }}
        value={values.join("\n")}
        readOnly={readOnly}
        onChange={(e) => onChange(e.target.value.split("\n").filter((l) => l.trim() !== ""))}
      />
    </div>
  );
}

export default function DesignSetup({ onSaved }: { onSaved: () => void }) {
  const { atLeast, level } = useExpertise();
  const [doc, setDoc] = useState<DesignDoc | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const editable = atLeast("standard");

  useEffect(() => {
    fetch("/api/design")
      .then((r) => r.json())
      .then(setDoc)
      .catch((e) => setError(String(e)));
  }, []);

  const save = async () => {
    if (!doc) return;
    try {
      await fetch("/api/design", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(doc),
      }).then(async (r) => {
        if (!r.ok) throw new Error((await r.json()).detail ?? r.statusText);
      });
      setSaved(true);
      setError(null);
      onSaved();
    } catch (e: unknown) {
      setError(String((e as Error).message ?? e));
      setSaved(false);
    }
  };

  if (!doc) return <div className="dim">{error ?? "Loading design…"}</div>;

  return (
    <div>
      <h2 className="page-title">Design setup</h2>
      {level === "guided" && (
        <div className="teach">
          <b>One file describes the design:</b> what the top module is, which RTL and SDC
          files exist, and which libraries to use. Everything every stage consumes starts
          here. Editing unlocks at Standard level — ask your lead before changing libraries.
        </div>
      )}
      {error && <div className="error-banner">{error}</div>}
      {saved && <div className="ok-banner">Saved to design.yaml.</div>}

      <div className="card">
        <h3>Design</h3>
        <div className="param-row">
          <span className="param-name">name</span>
          <input
            value={doc.design.name}
            readOnly={!editable}
            onChange={(e) => setDoc({ ...doc, design: { ...doc.design, name: e.target.value } })}
          />
          <span className="param-doc">Project display name</span>
        </div>
        <div className="param-row">
          <span className="param-name">top</span>
          <input
            value={doc.design.top}
            readOnly={!editable}
            onChange={(e) => setDoc({ ...doc, design: { ...doc.design, top: e.target.value } })}
          />
          <span className="param-doc">Top-level module for elaboration</span>
        </div>
        <div className="param-row">
          <span className="param-name">rtl_language</span>
          <select
            value={doc.design.rtl_language}
            disabled={!editable}
            onChange={(e) =>
              setDoc({ ...doc, design: { ...doc.design, rtl_language: e.target.value } })
            }
          >
            <option value="systemverilog">systemverilog</option>
            <option value="verilog">verilog</option>
            <option value="vhdl">vhdl</option>
          </select>
          <span className="param-doc">
            Note: default tool mappings assume SystemVerilog — adjust the read command in the
            mapping if you change this.
          </span>
        </div>
      </div>

      <div className="card">
        <h3>Files</h3>
        <LinesEditor
          label="RTL files"
          values={doc.design.rtl_files}
          readOnly={!editable}
          hint="one path per line, relative to the project"
          onChange={(v) => setDoc({ ...doc, design: { ...doc.design, rtl_files: v } })}
        />
        <LinesEditor
          label="SDC constraint files"
          values={doc.design.sdc_files}
          readOnly={!editable}
          hint="standard SDC — portable across tools"
          onChange={(v) => setDoc({ ...doc, design: { ...doc.design, sdc_files: v } })}
        />
        <LinesEditor
          label="UPF files"
          values={doc.design.upf_files ?? []}
          readOnly={!editable}
          hint="power intent for multivoltage (Fusion Compiler load_upf)"
          onChange={(v) => setDoc({ ...doc, design: { ...doc.design, upf_files: v } })}
        />
      </div>

      <div className="card">
        <h3>Variables</h3>
        {Object.entries(doc.vars).map(([k, v]) => (
          <div className="param-row" key={k}>
            <span className="param-name">${"{"}{k}{"}"}</span>
            <input
              value={v}
              readOnly={!editable}
              onChange={(e) => setDoc({ ...doc, vars: { ...doc.vars, [k]: e.target.value } })}
            />
            <span className="param-doc">Referenced as ${"{"}{k}{"}"} in any path</span>
          </div>
        ))}
      </div>

      <div className="card">
        <h3>Libraries (corner: {doc.libraries[0]?.name ?? "—"})</h3>
        {doc.libraries[0] && (
          <>
            <LinesEditor
              label="Timing libraries (.lib)"
              values={doc.libraries[0].timing_libs}
              readOnly={!editable}
              onChange={(v) => {
                const libraries = [...doc.libraries];
                libraries[0] = { ...libraries[0], timing_libs: v };
                setDoc({ ...doc, libraries });
              }}
            />
            <LinesEditor
              label="Library search paths"
              values={doc.libraries[0].search_paths}
              readOnly={!editable}
              onChange={(v) => {
                const libraries = [...doc.libraries];
                libraries[0] = { ...libraries[0], search_paths: v };
                setDoc({ ...doc, libraries });
              }}
            />
            <LinesEditor
              label="NDM reference libraries (Fusion Compiler)"
              values={doc.libraries[0].ndm_ref_libs ?? []}
              readOnly={!editable}
              hint="physical .ndm cell libraries — create_lib -ref_libs"
              onChange={(v) => {
                const libraries = [...doc.libraries];
                libraries[0] = { ...libraries[0], ndm_ref_libs: v };
                setDoc({ ...doc, libraries });
              }}
            />
            <div className="param-row">
              <span className="param-name">tech_file</span>
              <input
                value={doc.libraries[0].tech_file ?? ""}
                readOnly={!editable}
                onChange={(e) => {
                  const libraries = [...doc.libraries];
                  libraries[0] = { ...libraries[0], tech_file: e.target.value || null };
                  setDoc({ ...doc, libraries });
                }}
              />
              <span className="param-doc">Technology file — create_lib -technology</span>
            </div>
          </>
        )}
        <div className="dim">
          TLU+ parasitics (max/min/map) and multi-corner (MMMC) round-trip via the file even
          when not shown here.
        </div>
      </div>

      {editable && (
        <div className="row">
          <button className="primary" onClick={save}>
            Save design.yaml
          </button>
          <span className="dim">
            Prefer a text editor? Edit <code>design.yaml</code> directly — this page reloads
            from the file.
          </span>
        </div>
      )}
    </div>
  );
}
