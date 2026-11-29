// One of the four headline numbers at the top of a group's page.
interface StatCardProps {
  label: string;
  value: string;
  note: string;
}

export function StatCard({ label, value, note }: StatCardProps) {
  return (
    <section className="card stat-card">
      <p className="small muted">{label}</p>
      <p className="heading">{value}</p>
      <p className="small faint">{note}</p>
    </section>
  );
}
