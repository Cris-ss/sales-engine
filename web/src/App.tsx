import { MotionConfig } from "framer-motion";
import { Route, Routes, useLocation } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { PageTransition } from "./components/motion";
import { ToastProvider } from "./components/states";
import { KanbanPage } from "./features/kanban/KanbanPage";
import { LeadDetailDrawer } from "./features/leads/LeadDetailDrawer";
import { LeadListPage } from "./features/leads/LeadListPage";
import { MapPage } from "./features/map/MapPage";
import { MetricsPage } from "./features/metrics/MetricsPage";
import { ProspeccaoPage } from "./features/prospeccao/ProspeccaoPage";
import { SistemaPage } from "./features/sistema/SistemaPage";
import { WhatsappPage } from "./features/whatsapp/WhatsappPage";

export default function App() {
  const { pathname } = useLocation();
  return (
    <MotionConfig reducedMotion="user">
      <ToastProvider>
        <AppShell>
          <PageTransition key={pathname}>
            <Routes>
              <Route path="/" element={<LeadListPage />} />
              <Route path="/kanban" element={<KanbanPage />} />
              <Route path="/mapa" element={<MapPage />} />
              <Route path="/metricas" element={<MetricsPage />} />
              <Route path="/prospeccao" element={<ProspeccaoPage />} />
              <Route path="/whatsapp" element={<WhatsappPage />} />
              <Route path="/sistema" element={<SistemaPage />} />
              <Route path="*" element={<p className="estado">Página não encontrada.</p>} />
            </Routes>
          </PageTransition>
          <LeadDetailDrawer />
        </AppShell>
      </ToastProvider>
    </MotionConfig>
  );
}
