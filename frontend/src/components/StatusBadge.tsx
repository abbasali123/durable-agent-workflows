import type { Status } from "../types";
import { STATUS_LABEL, STATUS_TONE } from "../utils";

export const StatusBadge = ({ status }: { status: Status }) => <span className={`badge ${STATUS_TONE[status]}`}>{STATUS_LABEL(status)}</span>;
export const RiskBadge = ({ risk }: { risk: string | null }) =>
  risk ? <span className={`badge ${risk === "high" ? "bad" : risk === "medium" ? "warn" : "good"}`}>{risk} risk</span> : null;
