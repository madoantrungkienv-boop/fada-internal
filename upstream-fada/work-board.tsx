import { useEffect, useState } from "react";
import { Link } from "react-router";
import { PageHeader } from "@/components/shared/page-header";
import { Button } from "@/components/ui/button";
import { TeamDetailPage } from "@/pages/teams/team-detail-page";
import { useTeams } from "@/pages/teams/hooks/use-teams";
import { useAuthStore } from "@/stores/use-auth-store";

export function FadaWorkBoard() {
  const { teams, loading, load } = useTeams();
  const connected = useAuthStore(state => state.connected);
  const [selected, setSelected] = useState("");

  useEffect(() => {
    if (connected) void load();
  }, [connected, load]);

  const team = teams.find(item => item.id === selected);
  if (connected && team) {
    return <TeamDetailPage key={team.id} teamId={team.id} onBack={() => setSelected("")} />;
  }

  return (
    <div className="space-y-4 p-4 sm:p-6">
      <PageHeader title="Công việc Fada" />
      {!connected || loading ? (
        <p role="status">{connected ? "Đang tải đội GoClaw…" : "Đang kết nối GoClaw…"}</p>
      ) : teams.length ? (
        <ul className="flex flex-wrap gap-2">
          {teams.map(item => (
            <li key={item.id}>
              <Button variant="outline" onClick={() => setSelected(item.id)}>{item.name}</Button>
            </li>
          ))}
        </ul>
      ) : (
        <>
          <p>Chưa có đội GoClaw được cấp quyền.</p>
          <Button asChild variant="outline"><Link to="/teams">Mở Teams</Link></Button>
        </>
      )}
    </div>
  );
}
