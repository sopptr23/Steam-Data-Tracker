// The app's pages and their addresses.
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { BackLink } from "./components/ui";
import { GroupPage } from "./pages/GroupPage";
import { GroupsPage } from "./pages/GroupsPage";
import { NewGroupPage } from "./pages/NewGroupPage";

function NotFound() {
  return (
    <main className="page">
      <div className="content">
        <BackLink />
        <h1 className="title-page">Page not found</h1>
      </div>
    </main>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<GroupsPage />} />
      <Route path="/new" element={<NewGroupPage />} />
      <Route path="/groups/:slug" element={<GroupPage />} />
      <Route path="/groups/:slug/edit" element={<NewGroupPage />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}
