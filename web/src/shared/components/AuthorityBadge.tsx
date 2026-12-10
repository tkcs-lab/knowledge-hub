import { Badge } from "@mantine/core";

interface Props {
  /** The authority category name, such as `authoritative`. */
  name: string;
  /** The rank of the category (higher is more trusted); decides the colour. */
  rank?: number | null;
}

export function authorityColor(rank: number | null | undefined): string {
  if (rank == null) return "gray";
  if (rank >= 3) return "indigo";
  if (rank === 2) return "blue";
  return "gray";
}

export function AuthorityBadge({ name, rank }: Props) {
  return (
    <Badge color={authorityColor(rank)} variant="light" tt="none">
      {name}
    </Badge>
  );
}

export default AuthorityBadge;
