// The expertise system: the same engine and files, a surface that matches the
// user. Guided teaches and guards; Standard works; Expert authors.

import { createContext, useContext, useEffect, useState } from "react";
import type { Level } from "./types";

export const LEVELS: { id: Level; label: string; hint: string }[] = [
  { id: "guided", label: "Guided", hint: "For newcomers: essential knobs, teaching notes, guardrails" },
  { id: "standard", label: "Standard", hint: "Full parameter and run control" },
  { id: "expert", label: "Expert", hint: "Author command mappings, gates and methodology" },
];

const LEVEL_RANK: Record<Level, number> = { guided: 0, standard: 1, expert: 2 };

interface ExpertiseCtx {
  level: Level;
  setLevel: (l: Level) => void;
  atLeast: (l: Level) => boolean;
  /** Should a param declared at `paramLevel` be shown at the current level? */
  showsParam: (paramLevel: Level) => boolean;
}

const Ctx = createContext<ExpertiseCtx>({
  level: "standard",
  setLevel: () => {},
  atLeast: () => true,
  showsParam: () => true,
});

export function ExpertiseProvider({ children }: { children: React.ReactNode }) {
  const [level, setLevel] = useState<Level>(() => {
    const saved = localStorage.getItem("sf-expertise");
    return saved === "guided" || saved === "standard" || saved === "expert" ? saved : "guided";
  });
  useEffect(() => localStorage.setItem("sf-expertise", level), [level]);

  const atLeast = (l: Level) => LEVEL_RANK[level] >= LEVEL_RANK[l];
  // Guided users see only guided params; standard/expert see everything.
  const showsParam = (paramLevel: Level) =>
    level === "guided" ? paramLevel === "guided" : true;

  return <Ctx.Provider value={{ level, setLevel, atLeast, showsParam }}>{children}</Ctx.Provider>;
}

export const useExpertise = () => useContext(Ctx);

export function ExpertiseSwitch() {
  const { level, setLevel } = useExpertise();
  return (
    <div className="segmented" role="radiogroup" aria-label="Expertise level">
      {LEVELS.map((l) => (
        <button
          key={l.id}
          role="radio"
          aria-checked={level === l.id}
          className={level === l.id ? "seg-on" : ""}
          title={l.hint}
          onClick={() => setLevel(l.id)}
        >
          {l.label}
        </button>
      ))}
    </div>
  );
}
