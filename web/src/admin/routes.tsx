import { Route, Routes } from "react-router";
import AppFrame from "../shared/components/AppFrame";
import StatusPage from "../shared/components/StatusPage";
import { AdminNav } from "./components/AdminNav";
import Audit from "./pages/Audit";
import Authority from "./pages/Authority";
import Datasets from "./pages/Datasets";
import Documents from "./pages/Documents";
import Groups from "./pages/Groups";
import Keys from "./pages/Keys";
import Labels from "./pages/Labels";
import Overview from "./pages/Overview";
import People from "./pages/People";
import Pipeline from "./pages/Pipeline";
import Processing from "./pages/Processing";
import Usage from "./pages/Usage";

const page = (element: React.ReactNode) => <AppFrame navbar={<AdminNav />}>{element}</AppFrame>;

export function AdminRoutes() {
  return (
    <Routes>
      <Route path="/" element={page(<Overview />)} />
      <Route path="/groups" element={page(<Groups />)} />
      <Route path="/people" element={page(<People />)} />
      <Route path="/labels" element={page(<Labels />)} />
      <Route path="/documents" element={page(<Documents />)} />
      <Route path="/datasets" element={page(<Datasets />)} />
      <Route path="/authority" element={page(<Authority />)} />
      <Route path="/processing" element={page(<Processing />)} />
      <Route path="/pipeline" element={page(<Pipeline />)} />
      <Route path="/keys" element={page(<Keys />)} />
      <Route path="/audit" element={page(<Audit />)} />
      <Route path="/usage" element={page(<Usage />)} />
      <Route path="*" element={page(<StatusPage kind="404" />)} />
    </Routes>
  );
}
