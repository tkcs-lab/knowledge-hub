import { Badge } from "@mantine/core";
import { isMock } from "../mocks/mode";

/** The "Sample data" badge, shown only while mock mode is on. */
export function Simulated() {
  if (!isMock()) return null;
  return (
    <Badge color="yellow" variant="filled" c="dark.9" data-testid="simulated">
      Sample data
    </Badge>
  );
}

export default Simulated;
