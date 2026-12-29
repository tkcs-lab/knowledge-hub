import { Route, Routes } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { hubApi } from "../shared/api/client";
import { unwrap } from "../shared/api/errors";
import { queryKeys, staleTime } from "../shared/api/queries";
import AppFrame from "../shared/components/AppFrame";
import { NavList } from "./components/NavList";
import { readerNav } from "./nav";
import Dataset from "./pages/Dataset";
import Datasets from "./pages/Datasets";
import Document from "./pages/Document";
import Home from "./pages/Home";
import Library from "./pages/Library";
import NotFound from "./pages/NotFound";
import Profile from "./pages/Profile";
import Record from "./pages/Record";
import Review from "./pages/Review";
import Reviews from "./pages/Reviews";
import Search from "./pages/Search";
import SignIn from "./pages/SignIn";

function Shell({ children }: { children: React.ReactNode }) {
  const me = useQuery({
    queryKey: queryKeys.me,
    staleTime: staleTime.me,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/me")),
  });
  const facets = useQuery({
    queryKey: queryKeys.facets,
    staleTime: staleTime.facets,
    enabled: me.data !== undefined,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/facets")),
  });
  return (
    <AppFrame navbar={me.data ? <NavList entries={readerNav(me.data, facets.data)} /> : undefined}>{children}</AppFrame>
  );
}

const page = (element: React.ReactNode) => <Shell>{element}</Shell>;

export function ReaderRoutes() {
  return (
    <Routes>
      <Route path="/signin" element={<SignIn />} />
      <Route path="/" element={page(<Home />)} />
      <Route path="/library/*" element={page(<Library />)} />
      <Route path="/search" element={page(<Search />)} />
      <Route path="/datasets" element={page(<Datasets />)} />
      <Route path="/datasets/:name" element={page(<Dataset />)} />
      <Route path="/reviews" element={page(<Reviews />)} />
      <Route path="/reviews/:rev" element={page(<Review />)} />
      <Route path="/doc/:uuid" element={page(<Document />)} />
      <Route path="/doc/:uuid/v/:number" element={page(<Document />)} />
      <Route path="/rec/:uuid" element={page(<Record />)} />
      <Route path="/profile" element={page(<Profile />)} />
      <Route path="*" element={page(<NotFound />)} />
    </Routes>
  );
}

