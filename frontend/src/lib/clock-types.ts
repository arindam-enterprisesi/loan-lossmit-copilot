// The compliance clock as the screens see it (contracts/openapi.yaml: ComplianceClockOut). The shapes are
// the contract's own. The screens work out no date and no status.
import type { components } from "./api-types";

type S = components["schemas"];

export type ComplianceClock = S["ComplianceClockOut"];
export type TimingItem = S["TimingItemOut"];
export type TimingStatus = TimingItem["status"];
export type TimingStep = S["TimingStep"];
export type TimingDraftType = S["TimingHoldOverrideIn"]["draft_type"];

export interface HoldOverrideRequest {
  step: TimingStep;
  /** For a release only: the communication let through. */
  draft_type?: TimingDraftType;
  reason: string;
}
