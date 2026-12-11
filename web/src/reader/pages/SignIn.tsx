import { Button, Center, Stack, Text, Title } from "@mantine/core";
import { useBranding } from "../../shared/theme/BrandingProvider";

export default function SignIn() {
  const brand = useBranding();
  return (
    <Center mih="100vh" p="md">
      <Stack align="center" gap="md" maw={420}>
        {brand.logo_url ? <img src={brand.logo_url} alt="" height={64} /> : null}
        <Text fw={700}>{brand.name}</Text>
        <Title order={1} ta="center">
          {brand.welcome_title || brand.name}
        </Title>
        {brand.welcome_text ? <Text ta="center">{brand.welcome_text}</Text> : null}
        <Button component="a" href="/auth/login" size="md">
          Sign in
        </Button>
      </Stack>
    </Center>
  );
}
