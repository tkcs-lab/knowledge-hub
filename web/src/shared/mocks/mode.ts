export const isMock = () =>
  import.meta.env.MODE === "mock" || import.meta.env.MODE === "admin-mock" || import.meta.env.MODE === "test";
