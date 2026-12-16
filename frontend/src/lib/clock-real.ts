// The backend's compliance clock is already in the screens' shape. It works nothing out.
import type { components } from "./api-types";
import type { ComplianceClock } from "./clock-types";

export type RealComplianceClock = components["schemas"]["ComplianceClockOut"];

export const toComplianceClock = (real: RealComplianceClock): ComplianceClock => real;
