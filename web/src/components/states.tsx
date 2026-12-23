import { AnimatePresence, motion } from "framer-motion";
import { AlertCircle, AlertTriangle, CheckCircle2, Inbox, Loader2 } from "lucide-react";
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import { ApiErro } from "../api/client";
import { SPRING_SNAPPY } from "./motion";

export function Carregando({ texto = "Carregando…" }: { texto?: string }) {
  return (
    <div className="estado estado-loading" role="status" aria-live="polite">
      <Loader2 size={15} className="spin" aria-hidden="true" />
      <span>{texto}</span>
    </div>
  );
}

export function ErroBox({ erro, onTentar }: { erro: unknown; onTentar?: () => void }) {
  const msg = erro instanceof ApiErro ? erro.message : erro instanceof Error ? erro.message : "Erro desconhecido.";
  return (
    <div className="estado erro" role="alert">
      <AlertCircle size={15} aria-hidden="true" className="estado-ico" />
      <span>
        <strong>Algo deu errado.</strong> {msg}
      </span>
      {onTentar && (
        <button className="btn btn-pequeno" onClick={onTentar}>Tentar de novo</button>
      )}
    </div>
  );
}

export function Vazio({ texto, children }: { texto: string; children?: ReactNode }) {
  return (
    <div className="estado vazio">
      <Inbox size={22} strokeWidth={1.5} aria-hidden="true" className="estado-ico" />
      <p>{texto}</p>
      {children}
    </div>
  );
}

/* ---------- Toasts (feedback de ações com física de mola) ---------- */
interface Toast { id: number; tipo: "ok" | "erro" | "aviso"; texto: string }
const ToastCtx = createContext<(tipo: Toast["tipo"], texto: string) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [itens, setItens] = useState<Toast[]>([]);
  const mostrar = useCallback((tipo: Toast["tipo"], texto: string) => {
    const id = Date.now() + Math.random();
    setItens((v) => [...v, { id, tipo, texto }]);
    setTimeout(() => setItens((v) => v.filter((t) => t.id !== id)), 6000);
  }, []);
  return (
    <ToastCtx.Provider value={mostrar}>
      {children}
      <div className="toasts" aria-live="polite">
        <AnimatePresence initial={false}>
          {itens.map((t) => (
            <motion.div
              key={t.id}
              layout
              initial={{ opacity: 0, y: 18, scale: 0.94 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, x: 24, scale: 0.95 }}
              transition={SPRING_SNAPPY}
              className={`toast toast-${t.tipo}`}
              role={t.tipo === "erro" ? "alert" : "status"}
            >
              {t.tipo === "ok" && <CheckCircle2 size={15} aria-hidden="true" />}
              {t.tipo === "erro" && <AlertCircle size={15} aria-hidden="true" />}
              {t.tipo === "aviso" && <AlertTriangle size={15} aria-hidden="true" />}
              <span>{t.texto}</span>
            </motion.div>
          ))}
        </AnimatePresence>
      </div>
    </ToastCtx.Provider>
  );
}
