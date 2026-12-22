import type { Schema } from "@/api/client";

type Source = Pick<Schema["EvidenceCard"], "card_id" | "round_numbers">;
export type EvidenceChoice = { cardId: string; roundNo?: number };

export function citedRound<T extends Source>(cards: T[], choice?: EvidenceChoice): { card: T | undefined; roundNo?: number } {
  const card = cards.find(c => c.card_id === choice?.cardId) ?? cards[0];
  const keepRound = card && choice?.cardId === card.card_id && choice.roundNo !== undefined &&
    card.round_numbers.includes(choice.roundNo);
  return { card, roundNo: keepRound ? choice.roundNo : card?.round_numbers[0] };
}

export function roundCases(records: Schema["RoundView"]["case_access_records"]) {
  const cited: string[] = [], lookups: string[] = [];
  for (const record of records) {
    const text = (key: string) => typeof record[key] === "string" ? record[key].trim() : "";
    const source = text("case_source_id");
    const wiki = source === "corp-wiki";
    const label = wiki ? "企业 Wiki" : source === "bwd-kb" ? "BWD 案例库" : source || "来源未标明";
    const id = wiki ? text("page_id") || text("wiki_page_id") : text("node_ref");
    const version = wiki ? text("revision") || text("version") : text("snapshot_id");
    const count = record.hit_count;
    if (count === 0) lookups.push([label, "未命中案例", version].filter(Boolean).join(" · "));
    else if (count != null && (typeof count !== "number" || !Number.isInteger(count) || count < 0))
      lookups.push(label + " · 命中结果无法核对");
    else if (id) cited.push([label, id, version || "未记录版本"].join(" · "));
    else if (typeof count === "number") lookups.push(label + " · 命中 " + count + " 条，未记录具体条目");
    else lookups.push([label, "仅记录来源，未记录具体条目", version].filter(Boolean).join(" · "));
  }
  return { cited, lookups };
}
