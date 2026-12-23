import { useQueryClient } from "@tanstack/react-query";
import { motion } from "framer-motion";
import {
  BarChart3,
  Kanban,
  List,
  MapPin,
  MessageSquare,
  Radar,
  RefreshCw,
  Terminal,
} from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { AutoRefreshContext } from "../api/hooks";
import { useWaStatus } from "../api/whatsapp";
import { buscaSoFiltros } from "../lib/filtros";
import { ExportButton } from "./ExportButton";
import { SPRING_SNAPPY } from "./motion";

const ABAS = [
  { to: "/", rotulo: "Lista", fim: true, Icon: List },
  { to: "/kanban", rotulo: "Kanban", Icon: Kanban },
  { to: "/mapa", rotulo: "Mapa", Icon: MapPin },
  { to: "/metricas", rotulo: "Métricas", Icon: BarChart3 },
  { to: "/prospeccao", rotulo: "Procurar leads", Icon: Radar },
  { to: "/whatsapp", rotulo: "WhatsApp", Icon: MessageSquare },
];

export function AppShell({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const { search } = useLocation();
  const wa = useWaStatus().data;
  const aceites = wa?.aceites_pendentes ?? 0;
  useEffect(() => {
    // Aviso visível mesmo com outra janela na frente: "(2) ..." no título.
    document.title = aceites > 0 ? `(${aceites}) Sales Engine` : "Sales Engine";
  }, [aceites]);
  const [auto, setAuto] = useState<boolean>(() => localStorage.getItem("auto-refresh") === "1");
  const [atualizando, setAtualizando] = useState(false);
  useEffect(() => localStorage.setItem("auto-refresh", auto ? "1" : "0"), [auto]);

  const conectado = !!wa && wa.gateway_ativo && wa.estado === "conectado";
  const comFiltros = (to: string) => ({ pathname: to, search: buscaSoFiltros(search) }); // os filtros acompanham o usuário

  const aoAtualizar = () => {
    setAtualizando(true);
    qc.invalidateQueries();
    setTimeout(() => setAtualizando(false), 600);
  };

  return (
    <AutoRefreshContext.Provider value={auto ? 30_000 : false}>
      <div className="shell">
        <header className="topo-shell">
          <div className="topo">
            <div className="marca-wrap">
              <span className="marca-icone" aria-hidden="true">
                <svg width="15" height="15" viewBox="0 0 16 16" fill="none">
                  <path d="M2.5 3.5H13.5L9.5 8.5V12.5L6.5 11V8.5L2.5 3.5Z" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
                </svg>
              </span>
              <h1 className="marca">Sales Engine</h1>
              <span className="marca-tag" aria-hidden="true">DESK</span>
            </div>

            <div className="topo-acoes">
              <NavLink
                to={comFiltros("/whatsapp")}
                className={`pilula pilula-status ${conectado ? "pilula-conectado" : ""}`}
                title={wa ? `WhatsApp: ${wa.estado}` : "Carregando estado do WhatsApp"}
              >
                <span className={conectado ? "ponto ponto-ok" : "ponto"} aria-hidden="true" />
                <span>{wa ? (conectado ? "conectado" : "desconectado") : "…"}</span>
                <span className="sep" aria-hidden="true">·</span>
                <span className="modo-label">{wa?.modo_envio === "automatico" ? "automático" : "copiloto"}</span>
              </NavLink>

              <label className={`pilula auto ${auto ? "auto-ativo" : ""}`} title="Recarrega os dados a cada 30 s">
                <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} />
                <span>Auto-atualizar</span>
              </label>

              <button className="pilula" onClick={aoAtualizar}>
                <RefreshCw size={13} className={atualizando ? "spin" : ""} aria-hidden="true" />
                Atualizar
              </button>

              <ExportButton />

              <NavLink
                to={comFiltros("/sistema")}
                className={({ isActive }) => (isActive ? "pilula pilula-forte ativa" : "pilula pilula-forte")}
              >
                <Terminal size={13} aria-hidden="true" />
                Sistema
              </NavLink>
            </div>
          </div>

          <nav aria-label="Telas" className="abas-barra">
            <div className="abas">
              {ABAS.map(({ to, rotulo, fim, Icon }) => (
                <NavLink
                  key={to}
                  to={comFiltros(to)}
                  end={fim}
                  className={({ isActive }) => (isActive ? "aba ativa" : "aba")}
                >
                  {({ isActive }) => (
                    <>
                      {isActive && (
                        <motion.span
                          layoutId="nav-active-glow"
                          className="aba-bg"
                          transition={SPRING_SNAPPY}
                          aria-hidden="true"
                        />
                      )}
                      <Icon size={14} strokeWidth={1.75} aria-hidden="true" className="aba-ico" />
                      <span className="aba-txt">{rotulo}</span>
                      {to === "/whatsapp" && aceites > 0 && (
                        <span className="badge-nav" title="Aceites aguardando você">
                          {aceites}
                        </span>
                      )}
                      {isActive && (
                        <motion.span
                          layoutId="nav-active-bar"
                          className="aba-linha"
                          transition={SPRING_SNAPPY}
                          aria-hidden="true"
                        />
                      )}
                    </>
                  )}
                </NavLink>
              ))}
            </div>
          </nav>
        </header>

        <div className="app">
          <main>{children}</main>
        </div>
      </div>
    </AutoRefreshContext.Provider>
  );
}
