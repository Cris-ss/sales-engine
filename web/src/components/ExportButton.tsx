import { ChevronDown, Download } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { urlExportacao } from "../api/client";
import { paramsApi, useFiltros } from "../lib/filtros";

/** Exporta TODOS os resultados do universo filtrado (não só a página visível). */
export function ExportButton() {
  const { filtros } = useFiltros();
  const [aberto, setAberto] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const params = paramsApi(filtros);

  useEffect(() => {
    if (!aberto) return;
    const fechar = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setAberto(false);
    };
    window.addEventListener("mousedown", fechar);
    return () => window.removeEventListener("mousedown", fechar);
  }, [aberto]);

  return (
    <div className="menu-wrap" ref={wrapRef}>
      <button className="btn" aria-haspopup="menu" aria-expanded={aberto} onClick={() => setAberto((v) => !v)}>
        <Download size={13} aria-hidden="true" />
        Exportar
        <ChevronDown size={12} aria-hidden="true" className={aberto ? "rot-180" : ""} />
      </button>
      {aberto && (
        <div className="menu" role="menu">
          <p className="menu-nota">Todos os leads dos filtros atuais, não só a página.</p>
          {(["csv", "xlsx"] as const).map((f) => (
            <a key={f} role="menuitem" className="menu-item" href={urlExportacao(f, params)} download onClick={() => setAberto(false)}>
              {f === "csv" ? "CSV (Excel em português)" : "Excel (.xlsx)"}
            </a>
          ))}
        </div>
      )}
    </div>
  );
}
