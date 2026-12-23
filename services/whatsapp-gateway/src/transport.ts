/** Fronteira com o WhatsApp. O gateway só conhece esta interface: os testes usam um transporte falso. */
export class NaoEnviado extends Error {
  /** Falha com CERTEZA de que nada foi entregue ao WhatsApp (ex.: sem conexão). Só estas podem ser repetidas. */
  constructor(mensagem: string) {
    super(mensagem);
    this.name = "NaoEnviado";
  }
}

export interface Transport {
  conectado(): boolean;
  /** JID real do número (via onWhatsApp), ou null se o número não tem WhatsApp. */
  resolverJid(telefoneE164: string): Promise<string | null>;
  /** `efemeroSeg`: o chat está com mensagens temporárias; a mensagem sai com a mesma duração (como o app faria). */
  enviarTexto(jid: string, texto: string, messageId: string, opcoes?: { efemeroSeg?: number | null }): Promise<void>;
  /** Indicador "digitando..." durante a espera. Melhor esforço: nunca lança erro. */
  digitando?(jid: string, ativo: boolean): Promise<void>;
}
