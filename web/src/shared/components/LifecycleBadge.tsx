import { Badge } from "@mantine/core";

export type LifecycleState =
  | "draft"
  | "published"
  | "withdrawn"
  | "pending"
  | "changes_requested"
  | "rejected"
  | "stale"
  | "retired";

const STATES: Record<LifecycleState, { label: string; color: string }> = {
  draft: { label: "Draft", color: "gray" },
  published: { label: "Published", color: "green" },
  withdrawn: { label: "Withdrawn", color: "gray" },
  pending: { label: "Pending review", color: "yellow" },
  changes_requested: { label: "Changes requested", color: "orange" },
  rejected: { label: "Rejected", color: "red" },
  stale: { label: "Stale", color: "orange" },
  retired: { label: "Retired", color: "gray" },
};

export function LifecycleBadge({ state }: { state: LifecycleState | string }) {
  const known = STATES[state as LifecycleState];
  return (
    <Badge color={known?.color ?? "gray"} variant="light" tt="none">
      {known?.label ?? state}
    </Badge>
  );
}

export default LifecycleBadge;
