import { SegmentedControl, Stack, Text, Title, useMantineColorScheme } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { hubApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys, staleTime } from "../../shared/api/queries";

export default function Profile() {
  const { colorScheme, setColorScheme } = useMantineColorScheme();
  const me = useQuery({
    queryKey: queryKeys.me,
    staleTime: staleTime.me,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/me")),
  });
  const list = (items: string[]) => (items.length > 0 ? items.join(", ") : "none");
  return (
    <Stack gap="sm">
      <Title order={1}>Profile</Title>
      <div aria-live="polite">
        {me.data ? (
          <Stack gap={4}>
            <Text>Email: {me.data.email}</Text>
            <Text>Groups: {list(me.data.groups)}</Text>
            <Text>Approver groups: {list(me.data.approver_groups)}</Text>
          </Stack>
        ) : (
          <Text c="dimmed">{me.isError ? "Could not load your profile." : "Loading…"}</Text>
        )}
      </div>
      <Text fw={500} id="theme-label">
        Theme
      </Text>
      <SegmentedControl
        aria-labelledby="theme-label"
        value={colorScheme}
        onChange={(v) => setColorScheme(v as "light" | "dark" | "auto")}
        data={[
          { value: "light", label: "Light" },
          { value: "dark", label: "Dark" },
          { value: "auto", label: "Auto" },
        ]}
      />
    </Stack>
  );
}
