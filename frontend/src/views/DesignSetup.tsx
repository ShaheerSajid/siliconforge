// Design setup: a form view over design.yaml. Guided users read; Standard+
// edit. The file remains the source of truth — "open in editor" is legitimate.
//
// PDK settings may come from a referenced tech bundle (design.tech ->
// tech/<pdk>/tech.yaml). Those are shown RESOLVED and read-only here; editing
// them in the project requires an explicit "override" action, because an inline
// libraries: list replaces the tech's corners wholesale.

import { useEffect, useState } from "react";
import { api } from "../api";
import { useExpertise } from "../expertise";
import type { DesignDoc, TechResponse } from "../types";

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
  const [tech, setTech] = useState<TechResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const editable = atLeast("standard");

  useEffect(() => {
    // api.design/api.tech check res.ok — a 500 lands in the error banner, not
    // in `doc` (where it would crash the render).
    api.design().then(setDoc).catch((e: Error) => setError(String(e.message ?? e)));
    api.tech().then(setTech).catch(() => setTech(null));
  }, []);

  const save = async () => {
    if (!doc) return;
    try {
      await api.saveDesign(doc);
      setSaved(true);
      setError(null);
      onSaved();
    } catch (e: unknown) {
      setError(String((e as Error).message ?? e));
      setSaved(false);
    }
  };

  // PDK values come from the tech bundle unless the project inlines its own.
  const techActive = !!doc?.tech && !!tech?.tech;
  const libsFromTech = techActive && (doc?.libraries?.length ?? 0) === 0;
  const showLibs = libsFromTech ? tech?.resolved_libraries ?? [] : doc?.libraries ?? [];

  // Materialize an editable inline copy of the tech's PDK config — an explicit
  // step, so a stray keystroke can't silently detach the project from its PDK.
  const overrideTech = () => {
    if (!doc || !tech) return;
    setDoc({ ...doc, libraries: tech.resolved_libraries });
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

      {techActive && (
        <div className="card">
          <h3>PDK / tech bundle</h3>
          <div className="param-row">
            <span className="param-name">tech</span>
            <input value={doc.tech ?? ""} readOnly />
            <span className="param-doc">
              {tech?.tech?.tech.process ?? tech?.tech?.tech.name} — PDK paths and corners come
              from this file; edit it directly (or via /api/tech) to change the PDK for every
              project that references it.
            </span>
          </div>
        </div>
      )}

      <div className="card">
        <h3>Variables{techActive ? " (resolved)" : ""}</h3>
        {Object.entries(techActive ? tech!.resolved_vars : doc.vars).map(([k, v]) => {
          const overridden = k in doc.vars; // project-level override wins per key
          const fromTech = techActive && !overridden;
          return (
            <div className="param-row" key={k}>
              <span className="param-name">${"{"}{k}{"}"}</span>
              <input
                value={overridden ? doc.vars[k] : v}
                readOnly={!editable || fromTech}
                onChange={(e) => setDoc({ ...doc, vars: { ...doc.vars, [k]: e.target.value } })}
              />
              <span className="param-doc">
                {fromTech ? `from tech bundle — add a project var '${k}' to override` : `Referenced as $\{${k}\} in any path`}
              </span>
            </div>
          );
        })}
      </div>

      <div className="card">
        <h3>
          Libraries (corner: {showLibs[0]?.name ?? "—"})
          {libsFromTech && <span className="dim" style={{ fontWeight: 400 }}> — from tech bundle, read-only</span>}
        </h3>
        {showLibs[0] && (
          <>
            <LinesEditor
              label="Timing libraries (.lib)"
              values={showLibs[0].timing_libs}
              readOnly={!editable || libsFromTech}
              onChange={(v) => {
                const libraries = [...doc.libraries];
                libraries[0] = { ...libraries[0], timing_libs: v };
                setDoc({ ...doc, libraries });
              }}
            />
            <LinesEditor
              label="Library search paths"
              values={showLibs[0].search_paths}
              readOnly={!editable || libsFromTech}
              onChange={(v) => {
                const libraries = [...doc.libraries];
                libraries[0] = { ...libraries[0], search_paths: v };
                setDoc({ ...doc, libraries });
              }}
            />
            <LinesEditor
              label="NDM reference libraries (Fusion Compiler)"
              values={showLibs[0].ndm_ref_libs ?? []}
              readOnly={!editable || libsFromTech}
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
                value={showLibs[0].tech_file ?? ""}
                readOnly={!editable || libsFromTech}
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
        {libsFromTech && editable && (
          <div className="row" style={{ marginTop: 8 }}>
            <button onClick={overrideTech}>Override in project</button>
            <span className="dim">
              Copies the tech bundle's corners into design.yaml as an editable inline
              override — this project then stops following the tech file's libraries.
            </span>
          </div>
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
