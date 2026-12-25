import type { GenerationExecutionSnapshot, GenerationPlan, Shot } from "../../../domain/types";
import type { Unit } from "../../episodes/episodeBatch";
import { adoptedSeconds } from "./generationUnitMedia";

export function overviewUnits(shots: Shot[], execution?: GenerationExecutionSnapshot | null, plan?: GenerationPlan | null): Unit[] {
  const order = new Map(shots.map((shot, i) => [shot.id, i]));
  const activeIds = new Set(execution?.active_generation_unit_ids);
  const planned = plan?.generation_units ?? [];
  const replaced = new Set(planned.map(unit => unit.replaces_unit_id ?? unit.id));
  const retained = (execution?.generation_units ?? []).filter(unit =>
    activeIds.has(unit.id) && unit.active !== false && !replaced.has(unit.id));
  return [...retained, ...planned].map(unit => {
    const ids = unit.source_shot_ids.filter(id => order.has(id));
    return {
      id: unit.id, shots: ids,
      scene: "scene_id" in unit ? unit.scene_id ?? null : null,
      predecessor: "predecessor_unit_id" in unit ? unit.predecessor_unit_id ?? null : null,
      requested: unit.requested_duration_seconds ?? 0,
      timeline: adoptedSeconds(unit) ?? 0,
    };
  }).filter(unit => unit.shots.length > 0)
    .sort((a, b) => order.get(a.shots[0])! - order.get(b.shots[0])!);
}
