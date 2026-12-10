import { Group, Text, Tree, UnstyledButton, type TreeNodeData } from "@mantine/core";
import { useMemo } from "react";
import { useNavigate } from "react-router";
import type { components } from "../../shared/api/schema";

type Facets = components["schemas"]["FacetsAnswer"];

/** The Library route of a facet value: `/library/<prefix>/<label>`. */
export const facetPath = (prefix: string, label: string) => `/library/${prefix}/${encodeURIComponent(label)}`;

/** One root per `ui.facets` entry, then Sources and Groups; counts in brackets. */
export function buildFacetNodes(facets: Facets): TreeNodeData[] {
  const roots: TreeNodeData[] = facets.facets.map((f) => ({
    value: `facet:${f.prefix}`,
    label: f.title,
    children: f.values.map((v) => ({
      value: facetPath(f.prefix, v.label),
      label: `${v.label} (${v.count})`,
    })),
  }));
  roots.push({
    value: "sources",
    label: "Sources",
    children: facets.sources.map((s) => ({
      value: `/library/source/${encodeURIComponent(s.source)}`,
      label: `${s.source} (${s.count})`,
    })),
  });
  roots.push({
    value: "groups",
    label: "Groups",
    children: facets.groups.map((g) => ({
      value: `/library/group/${encodeURIComponent(g.group)}`,
      label: `${g.group} (${g.count})`,
    })),
  });
  return roots;
}

export function FacetTree({ facets }: { facets: Facets }) {
  const navigate = useNavigate();
  const data = useMemo(() => buildFacetNodes(facets), [facets]);
  return (
    <nav aria-label="Library facets">
      <Tree
        data={data}
        levelOffset="md"
        renderNode={({ node, expanded, hasChildren, elementProps }) =>
          hasChildren ? (
            <Group gap={4} {...elementProps}>
              <Text fw={600} size="sm" aria-expanded={expanded}>
                {expanded ? "▾" : "▸"} {node.label}
              </Text>
            </Group>
          ) : (
            <Group gap={4} className={elementProps.className} style={elementProps.style}>
              <UnstyledButton size="sm" fz="sm" onClick={() => navigate(node.value)}>
                {node.label}
              </UnstyledButton>
            </Group>
          )
        }
      />
    </nav>
  );
}

export default FacetTree;
