import { motion } from "framer-motion";
import { PAGE_SIZE, useLeads } from "../../api/hooks";
import { ActiveFilterChips, GlobalFilterBar } from "../../components/GlobalFilterBar";
import { SPRING_SNAPPY, staggerContainer } from "../../components/motion";
import { Carregando, ErroBox, Vazio } from "../../components/states";
import { paramsApi, useFiltros } from "../../lib/filtros";
import { LeadCard } from "./LeadCard";
import { LeadTable } from "./LeadTable";

export function LeadPagination({ page, total }: { page: number; total: number }) {
  const { setLocal } = useFiltros();
  const paginas = Math.max(1, Math.ceil(total / PAGE_SIZE));
  return (
    <nav className="paginacao" aria-label="Paginação">
      <button className="btn" disabled={page <= 1} onClick={() => setLocal("page", 1)}>« Primeira</button>
      <button className="btn" disabled={page <= 1} onClick={() => setLocal("page", page - 1)}>‹ Anterior</button>
      <span aria-live="polite" className="pag-info">Página {page} de {paginas} · {total.toLocaleString("pt-BR")} leads</span>
      <button className="btn" disabled={page >= paginas} onClick={() => setLocal("page", page + 1)}>Próxima ›</button>
      <button className="btn" disabled={page >= paginas} onClick={() => setLocal("page", paginas)}>Última »</button>
    </nav>
  );
}

export function LeadListPage() {
  const { filtros, page, vista, setLocal, limparFiltros } = useFiltros();
  const { data, isLoading, isFetching, error, refetch } = useLeads(paramsApi(filtros), page);

  return (
    <>
      <div className="page-head">
        <div>
          <span className="eyebrow">Base comercial</span>
          <h2 className="page-title">Carteira de Leads</h2>
        </div>
        {data && (
          <div className="page-stat" aria-live="polite">
            <span className="page-stat-num">{data.total.toLocaleString("pt-BR")}</span>
            <span className="page-stat-lbl">leads no filtro{isFetching && !isLoading ? " · atualizando…" : ""}</span>
          </div>
        )}
      </div>

      <GlobalFilterBar extras />
      <ActiveFilterChips />
      <div className="barra-lista">
        <span className="muted" aria-live="polite">
          {data ? `${data.total.toLocaleString("pt-BR")} leads` : ""} {isFetching && !isLoading ? "· atualizando…" : ""}
        </span>
        <div role="group" aria-label="Modo de exibição" className="segmentado">
          {(["tabela", "cards"] as const).map((m) => (
            <button
              key={m}
              className={vista === m ? "ativo" : ""}
              aria-pressed={vista === m}
              onClick={() => setLocal("vista", m)}
            >
              {vista === m && <motion.span layoutId="vista-seg-pill" className="seg-bg" transition={SPRING_SNAPPY} aria-hidden="true" />}
              <span className="seg-txt">{m === "tabela" ? "Tabela" : "Cards"}</span>
            </button>
          ))}
        </div>
      </div>

      {isLoading && <Carregando texto="Carregando leads…" />}
      {error && <ErroBox erro={error} onTentar={() => refetch()} />}
      {data && data.itens.length === 0 && (
        <Vazio texto="Nenhum lead encontrado com esses filtros.">
          <button className="btn" onClick={limparFiltros}>Limpar filtros</button>
        </Vazio>
      )}
      {data && data.itens.length > 0 && (
        <>
          {vista === "tabela" ? (
            <LeadTable itens={data.itens} />
          ) : (
            <motion.div
              className="grade-cards"
              variants={staggerContainer}
              initial="hidden"
              animate="show"
            >
              {data.itens.map((l) => <LeadCard key={l.id} lead={l} />)}
            </motion.div>
          )}
          <LeadPagination page={data.page} total={data.total} />
        </>
      )}
    </>
  );
}
