// The home page: a "+ New group" button, then one row per saved group (Figma: A1 · Groups).
import { Link } from "react-router-dom";
import { api } from "../api";
import { ButtonLink, ErrorBox } from "../components/ui";
import type { GroupCard } from "../types";
import { useLoad, usePageTitle } from "../useLoad";

const chevron = (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
    <path d="M6 3.5l4.5 4.5L6 12.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

function GroupRow({ group }: { group: GroupCard }) {
  const detail = [`${group.game_count} games`, group.seed_names.join(", ")].filter(Boolean).join(" · ");
  return (
    <Link to={`/groups/${group.slug}`} className="group-row">
      <span className="group-row-text">
        <span className="body-strong">{group.name}</span>
        <span className="small muted ellipsis" title={detail}>
          {detail}
        </span>
      </span>
      <span className="faint">{chevron}</span>
    </Link>
  );
}

export function GroupsPage() {
  usePageTitle("Groups");
  const { data, error, loading } = useLoad(api.groups, "groups");
  return (
    <main className="page">
      <div className="content content-narrow">
        <header className="header">
          <h1 className="title-page">Groups</h1>
          <p className="muted">Groups of similar Steam games, tracked daily.</p>
        </header>
        <ButtonLink variant="primary" to="/new" className="button-full">
          +&nbsp;&nbsp;New group
        </ButtonLink>
        {error && <ErrorBox message={`Couldn't load groups: ${error}`} />}
        <section className="section">
          <h2 className="small-strong muted">Saved groups</h2>
          {loading && <p className="small muted">Loading...</p>}
          {data?.length === 0 && <p className="empty-note">No groups yet.</p>}
          {data?.map((group) => (
            <GroupRow key={group.slug} group={group} />
          ))}
        </section>
      </div>
    </main>
  );
}
