"""Catálogo de direções visuais das prévias: cada prévia sai no estilo que combina com o perfil do cliente.

Inspirados nas famílias de layout de sites de advocacia da comunidade Figma (busca "lawyer"). São
REFERÊNCIAS DE ESTILO: nunca copiar um layout, texto ou marca existente. Referências (figma.com/pt-br/comunidade/file/...):
- corporativo_claro: 1000224878359129697 (Lawliet) e 1371661960578595602 (Template - Lawyer Page)
- verde_lima: 1329775158893423872 (Lawyer Landing Page)
- editorial_creme: 1109179005667863903 (Han Lawyer website)
- preto_ouro: 1327219499715134666 (Website lawyer)
- noturno_dourado: 1190633632466499694 (lawyer)
- colunas_bordo: 1085677230028305615 (Diseño Web Abogados)
- bento_minimal: 1450449845077505506 (Jina - Lawyer & Attorney)
- marinho_cobre: 1243197889287653874 (Client Lawer Website)

Política: `previa.estilos = true` usa todos; uma lista de ids usa só esses (ex.: ["verde_lima", "editorial_creme"]).
Sem `previa.estilos`, vale o texto único antigo de `previa.estilo`.

Escolha (`escolher_estilo`): pontua cada estilo pelo PERFIL do cliente (área de atuação e posicionamento no briefing,
no contexto do lead e no que ele escreveu) e pelas PREFERÊNCIAS explícitas (cores/estilo que o cliente ou o operador
pediram, que pesam mais). Empate (inclusive sem perfil nenhum) = desempate pelo id da prévia, para variar.
"""
from __future__ import annotations

import re
import unicodedata

# Vale para todos os estilos: o que não pode variar de uma prévia para outra.
COMUM = (
    "REGRAS QUE VALEM PARA QUALQUER ESTILO: contraste sempre legível (texto claro em fundo escuro ou escuro em fundo claro; "
    "nunca palavra de destaque escura sobre fundo escuro); menu do topo legível desde o primeiro instante; LOGO sem caixa, "
    "sem borda e sem fundo atrás do símbolo, com símbolo do nicho em SVG inline de traço fino (advocacia = balança da "
    "justiça; contabilidade = gráfico ascendente; odontologia = dente estilizado; outros = monograma com as iniciais), "
    "ao lado do nome; botão principal de WhatsApp verde (#22C55E) e botão flutuante de WhatsApp; revelação na rolagem com "
    "IntersectionObserver (conteúdo só fica escondido se a classe 'js' estiver no <html>; revele também o que já ficou "
    "acima da tela, ex.: boundingClientRect.top < 0, para rolagem rápida nunca deixar bloco invisível; e nunca observe um "
    "elemento escondido pelo PRÓPRIO clip-path, porque o navegador o considera fora da tela e ele nunca aparece: observe o pai ou "
    "use a posição na rolagem);NADA de contadores ou números "
    "inventados (anos de experiência, casos ganhos, clientes atendidos); animações só com transform/opacity, leves no celular "
    "e desligadas com prefers-reduced-motion. Siga a direção abaixo À RISCA: paleta, fontes e composição dela, não as de um "
    "site escuro genérico. Nada de vermelho vivo (destaques, linhas, ícones ou botões): passa urgência, não confiança; o bordô "
    "escuro do estilo clássico com colunas é a única exceção."
)

# Movimento que os estilos "fiéis a uma referência" pedem: sem ele a prévia fica "seca".
MOVIMENTO_RICO = (
    "MOVIMENTO (obrigatório, a página NÃO pode parecer estática; tudo em CSS + JavaScript puro inline): 1) título "
    "principal entrando palavra por palavra (cada palavra sobe e sai do desfoque, atraso escalonado ~80 ms) e a palavra "
    "de destaque com um brilho que passa por ela; 2) subtítulo, botões e selos entrando em sequência logo depois; "
    "3) cabeçalho que fica fixo, ganha fundo com desfoque e encolhe ao rolar; 4) revelação na rolagem em TODA seção, "
    "com atraso escalonado entre itens irmãos (cartões, itens de lista, colunas); 5) parallax suave nas imagens e formas "
    "decorativas (velocidades diferentes); 6) botões com efeito magnético leve e preenchimento que desliza no hover; "
    "7) cartões que sobem e ganham sombra no hover; 8) uma barra fina de progresso de leitura no topo; 9) links do "
    "menu com sublinhado que cresce do centro (a classe do sublinhado NÃO pode sobrescrever o position de elemento "
    "posicionado: nada de link sobreposto a outro). Durações 400-900 ms com easing suave (cubic-bezier(.2,.7,.2,1)). A "
    "animação de abertura do topo NÃO espera foto nem fonte carregar e termina em até ~1,5 s: nome e botão principal "
    "legíveis em menos de 1 s."
)

ESTILOS: dict[str, dict[str, str]] = {
    # Fiel ao "lawyer" de Raj Parkhiya (Figma Community 1190633632466499694). Só o topo é público; as outras seções
    # estendem a mesma linguagem (foto escura desfocada, menu lateral vertical, monograma, serifa sóbria, latão discreto).
    "noturno_dourado": {
        "nome": "Noturno e dourado",
        "direcao": (
            "Reproduza com FIDELIDADE esta linguagem de site de advocacia cinematográfico e escuro, com o conteúdo do "
            "cliente. PALETA EXATA: preto #0B0B0C (fundo), grafite #16171A e #1F2125 (painéis), cinza #8A8D92 (texto "
            "secundário), off-white #EDEBE7 (texto), e um único acento LATÃO/dourado envelhecido #B08D57 usado com muita "
            "parcimônia (filetes, números de seção, ícones, hover), nunca em blocos grandes. FONTES: títulos em Bitter "
            "600/700 (serifa sóbria e robusta), corpo em Open Sans 300/400, menu e rótulos em Open Sans 400 caixa alta "
            "pequena (~12px) com espaçamento ~0.12em. SEÇÕES, NESTA ORDEM: 1) HERO em tela cheia (100vh): foto de AMBIENTE "
            "em TONS DE CINZA (filter: grayscale(1)), desfocada (blur ~6px) e escurecida, com VINHETA forte nas bordas "
            "(radial-gradient para preto) e moldura escura de ~24px em volta, como uma tela de cinema. Por cima, SEM "
            "cabeçalho em faixa: a) no alto ao CENTRO, um MONOGRAMA com as iniciais separadas por uma barra vertical fina "
            "(ex.: \"M|T\", fonte fina grande ~40px) e o nome do escritório embaixo em caixa alta pequena fina; b) no alto à "
            "DIREITA, link em caixa alta pequena \"FALE CONOSCO\" (→ WhatsApp); c) à ESQUERDA, uma COLUNA LATERAL estreita "
            "(~110px) separada do resto por uma linha vertical fina branca 15% que vai de cima a baixo, com o MENU EMPILHADO "
            "na vertical (INÍCIO, SOBRE, ÁREAS, CONTATO), centralizado na altura, o item ativo com um traço latão curto ao "
            "lado; d) no CENTRO da tela, uma pergunta curta em Bitter 700 (~30px, ex.: \"Precisa de um advogado de "
            "confiança?\") e logo abaixo 2 linhas em Bitter 600 maiores (~38px) dizendo o que o escritório resolve, alinhadas "
            "como um bloco centralizado; o botão verde de WhatsApp vem abaixo, discreto; e) na base ao centro, um rótulo em "
            "caixa alta pequena (a área principal do cliente, ex.: \"DIREITO DE FAMÍLIA\") e embaixo uma seta/chevron fino "
            "que quica devagar (leva à próxima seção); f) no canto inferior direito, link em caixa alta \"INICIAR CONVERSA\" "
            "(→ WhatsApp). No celular a coluna lateral vira menu hambúrguer e o monograma fica à esquerda. A coluna lateral e "
            "o monograma continuam FIXOS ao rolar a página (a coluna ganha fundo preto 85% fora do hero). 2) SOBRE fundo "
            "#0B0B0C: grade 2 colunas, à esquerda foto de ambiente em cinza num retângulo alto com filete latão deslocado "
            "atrás; à direita rótulo latão \"01 — SOBRE\", h2 Bitter, parágrafos cinza. 3) ÁREAS DE ATUAÇÃO fundo #16171A: "
            "rótulo \"02 — ÁREAS\", h2, e grade de cartões escuros #1F2125 com borda branca 8%, ícone de traço fino latão, "
            "título Bitter e texto cinza; no hover a borda vira latão e um brilho suave segue o cursor. 4) FAIXA DE FOTO "
            "(parallax, ~60vh): foto de ambiente em cinza desfocada com vinheta e uma frase grande centralizada em Bitter "
            "itálico sobre ela. 5) COMO FUNCIONA fundo #0B0B0C: rótulo \"03 — ATENDIMENTO\", 3 passos lado a lado com números "
            "grandes em contorno (texto vazado com -webkit-text-stroke latão) e linha fina ligando os passos. 6) PERGUNTAS "
            "FREQUENTES fundo #16171A em acordeão com filetes e sinal + latão. 7) CHAMADA FINAL sobre foto em cinza com "
            "vinheta: h2 grande centralizado e botão de WhatsApp. 8) RODAPÉ #0B0B0C com o monograma, links pequenos em caixa "
            "alta cinza e filete superior. Tudo muito sóbrio: sem cores além das listadas, sem cantos muito arredondados "
            "(máx. 4px), muito espaço. IMAGENS: use as fotos de AMBIENTE fornecidas SEMPRE em tons de cinza, desfocadas e "
            "escurecidas, como clima de fundo (no hero, a de balança/martelo/escritório se houver), com a etiqueta discreta "
            "\"Sua foto entra aqui\" só na foto da seção SOBRE; sem fotos, use fundo grafite com grão sutil e uma balança "
            "grande em SVG de traço fino desfocada. "
            + MOVIMENTO_RICO
            + " Neste layout, em especial: no carregamento a tela abre como cinema (a moldura preta parte de cima e de baixo "
            "se afasta, ~700 ms) e a foto do hero sai do desfoque máximo para o desfoque leve enquanto faz zoom muito lento "
            "contínuo; a linha vertical da coluna lateral se DESENHA de cima para baixo (scaleY 0 → 1) e os itens do menu "
            "entram um a um vindos da esquerda; as duas barras do monograma se afastam e as letras aparecem; o título central "
            "entra palavra por palavra; o chevron quica em loop; a foto do hero acompanha o mouse com parallax sutil (±10px); "
            "o filete latão atrás da foto do SOBRE desliza para a posição; os números vazados dos passos se preenchem de "
            "latão ao entrar na tela; a faixa de foto tem parallax forte; os rótulos \"01 —\" têm o traço crescendo da "
            "esquerda; o link ativo do menu lateral acompanha a seção visível na rolagem."
        ),
    },
    "corporativo_claro": {
        "nome": "Corporativo claro e azul",
        "direcao": (
            "TEMA CLARO, limpo e confiável. Fundo branco e seções alternando #F4F7FB; texto #0F172A; cor principal azul royal "
            "(#1D4ED8) com azul-claro de apoio (#DBEAFE). Fonte única geométrica: Plus Jakarta Sans (títulos 800, corpo 400). "
            "Hero DIVIDIDO: à esquerda selo pequeno em pílula azul-clara, título grande em duas linhas com uma palavra em azul, "
            "texto curto e dois botões; à direita um grande retângulo arredondado (32px) em degradê azul suave marcado "
            "\"Sua foto aqui\", com 2-3 etiquetas flutuantes brancas com sombra (ex.: \"Atendimento online\", \"Resposta "
            "rápida\") flutuando devagar. Manchas de cor desfocadas (blobs) azuis no fundo. Áreas de atuação em cartões "
            "brancos com ícone SVG em círculo azul-claro e sombra suave que sobe no hover. Faixa azul cheia com chamada para "
            "o WhatsApp antes do rodapé. Rodapé azul-marinho (#0B1B3F). Sem fotos de ambiente no hero (se houver, use só "
            "numa faixa estreita, clara e desfocada)."
        ),
    },
    "verde_lima": {
        "nome": "Verde profundo e lima",
        # Fiel à "Lawyer Landing Page" (Joefrey Mahusay, Figma Community 1329775158893423872): mesma estrutura de seções,
        # paleta, tipografia e formas. Código, textos e imagens são nossos (o repositório dele não tem licença).
        "direcao": (
            "Reproduza com FIDELIDADE este layout de landing page de advocacia (estrutura, proporções, cores, fontes e formas), "
            "com o conteúdo do cliente. PALETA EXATA: verde primário #003D35, lima #D2DE32, quase-preto #1B1E21, cinza de texto "
            "#3F4242, branco. FONTES: títulos em Playfair Display 700 (serifa), corpo em Inter 400/500. Botões em pílula "
            "(border-radius 30px, padding 16px 20px): o principal lima com texto quase-preto (no hover fica transparente com "
            "borda branca); o escuro #1B1E21 com texto branco (no hover vira lima com texto escuro); e um link de texto "
            "branco/escuro com sublinhado que aparece no hover. Container de ~1200px. SEÇÕES, NESTA ORDEM: "
            "1) CABEÇALHO sobre o verde #003D35, transparente: logo à esquerda (escudo/brasão branco simples em SVG com a "
            "inicial, ou o símbolo do nicho), menu centralizado em branco com 4 itens, o item ativo com um pequeno ponto lima "
            "embaixo, e à direita um botão em pílula com contorno branco fino (\"Fale conosco\"). Menu hambúrguer no celular. "
            "2) HERO fundo #003D35, bem alto (padding ~10rem em cima, ~15rem embaixo no desktop): no canto superior esquerdo, "
            "3-4 arcos concêntricos finos (traço lima/verde-claro com baixa opacidade, ~700px, parcialmente fora da tela). "
            "Texto à esquerda (~60%): h1 branco Playfair grande (~60px desktop, 2 linhas), parágrafo branco 50% opacidade "
            "(max ~450px), botão lima \"Áreas de atuação\" + link branco \"Agendar atendimento\". À direita, imagem em ARCO "
            "(topo totalmente arredondado: border-radius 300px 300px 0 0), ~380px de largura e ~560px de altura, deslocada "
            "~80px para a esquerda sobrepondo levemente o texto, com uma cópia só de CONTORNO fino lima do mesmo arco atrás, "
            "deslocada ~30px para baixo e para a esquerda. Na base do arco, um SELO CIRCULAR escuro (#1B1E21, ~110px) com texto "
            "girando devagar em volta (SVG textPath, caixa alta e espaçado, frase curta sobre justiça/atendimento) e o símbolo "
            "no centro. 3) \"O QUE OFERECEMOS\": continua o verde, que ocupa só os ~3/4 da DIREITA da seção (o quarto da "
            "esquerda é branco); foto grande (~45% da largura, ~590px de altura, cantos retos) à esquerda, cruzando a borda do "
            "verde, com um retângulo LIMA chapado atrás dela saindo por baixo e pela esquerda. À direita: h2 branco Playfair "
            "(~40px), parágrafo branco 40% opacidade, lista em 2 colunas com ícone de estrelinha/brilho lima de 4 pontas antes "
            "de cada item (as áreas/serviços do cliente), e os mesmos 2 botões. 4) SERVIÇOS fundo branco: cabeçalho com h2 "
            "quase-preto à esquerda + parágrafo cinza, e botão escuro \"Todos os serviços\" alinhado à direita; grade de 3 "
            "colunas com espaço largo (~80px): cada item tem um ícone de traço fino em SVG (~74px, traço escuro) com um "
            "CÍRCULO LIMA (32px) atrás encostado no lado direito do ícone, título Playfair ~18px e texto cinza. "
            "5) POR QUE NÓS fundo branco: à esquerda imagem em ARCO INVERTIDO (base arredondada: border-radius 0 0 300px 300px, "
            "~530px de altura) com contorno fino verde deslocado atrás, e DOIS CARTÕES flutuantes com sombra forte e cantos "
            "20px sobrepostos à imagem: um verde #003D35 com texto branco no alto à esquerda e um lima com texto escuro "
            "embaixo à direita, com frases curtas SEM números (ex.: \"Atendimento humanizado\", \"Online e presencial\"). À "
            "direita: h2, parágrafo cinza, lista em 2 colunas com ícone de check, botão escuro + link. 6) COMPROMISSOS fundo "
            "#003D35: título branco centralizado e um carrossel com setas lima nas laterais e pontinhos lima embaixo, cada "
            "slide com um círculo de ícone e uma frase de compromisso do escritório em branco (NUNCA depoimento de cliente "
            "inventado). 7) PERGUNTAS FREQUENTES fundo branco: título Playfair centralizado em 2 linhas e acordeão com "
            "divisórias finas, sinal de + que gira para x, perguntas plausíveis para a área do cliente. 8) FAIXA DE CONTATO "
            "fundo LIMA #D2DE32: à esquerda um cartão com o topo branco (círculo \"Sua foto aqui\", nome e \"Advogado(a)\") e a "
            "parte de baixo verde #003D35 com a BASE EM ARCO, com linhas de WhatsApp e e-mail genérico (ícones lima), e um "
            "contorno fino escuro do mesmo formato deslocado atrás; à direita h2 escuro \"Fale com um advogado hoje\", "
            "parágrafo e botão escuro em pílula para o WhatsApp. 9) RODAPÉ #003D35 com arcos finos decorativos, colunas de "
            "links em branco 60% e linha de copyright. IMAGENS: nos dois arcos e na foto grande use as fotos de AMBIENTE "
            "fornecidas (escritório, biblioteca, balança), recortadas nas formas acima, com uma etiqueta pequena e discreta "
            "\"Sua foto entra aqui\"; sem fotos fornecidas, preencha as formas com degradê verde e o símbolo do nicho. "
            + MOVIMENTO_RICO
            + " Neste layout, em especial: as imagens em ARCO se revelam de baixo para cima com clip-path (inset 100% → 0) e "
            "a foto dentro faz zoom lento (scale 1.15 → 1); o contorno lima deslocado se DESENHA logo depois (stroke-dashoffset "
            "num SVG do arco); o selo gira continuamente e acelera um pouco conforme a rolagem; os arcos concêntricos do hero "
            "pulsam de leve (opacidade) e fazem parallax com o mouse; o retângulo lima do \"o que oferecemos\" desliza para a "
            "posição ao entrar na tela; nos serviços, o círculo lima atrás do ícone cresce no hover e o ícone se desenha "
            "(stroke-dashoffset) ao aparecer; os dois cartões do \"por que nós\" flutuam devagar (translateY em loop, fora de "
            "fase); o carrossel de compromissos passa sozinho a cada ~5 s com transição deslizante; o acordeão abre com altura "
            "animada; o cartão da faixa lima entra girando levemente (rotate -4° → 0)."
        ),
    },
    # Fiel ao "Han Lawyer website" (Figma Community 1109179005667863903). Só o topo é público; as outras seções
    # estendem a mesma linguagem (creme + preto, tela dividida ao meio, botões retos).
    "editorial_creme": {
        "nome": "Editorial creme",
        "direcao": (
            "Reproduza com FIDELIDADE esta linguagem de site de advogado boutique, minimalista e elegante, com o conteúdo do "
            "cliente. PALETA EXATA: creme #F7F3EE (painéis claros), preto #0E0E0E (botões, textos, painéis escuros), cinza "
            "#6B6B6B (texto secundário), grafite #2A2A2A, e fotos em tons escuros quentes. Sem nenhuma outra cor de destaque. "
            "FONTES: títulos em Playfair Display 700 (serifa alta, entrelinha justa ~1.15), corpo e menu em Nunito Sans 400/600; "
            "rótulos em caixa alta pequena com espaçamento ~0.08em. Botões RETANGULARES de cantos retos (border-radius 0-2px): "
            "preto com texto branco (\"Agendar conversa\"); no topo direito, um botão cinza-grafite translúcido pequeno "
            "(\"Ligar agora\" → WhatsApp). SEÇÕES, NESTA ORDEM: 1) HERO EM TELA DIVIDIDA, altura de tela cheia: METADE "
            "ESQUERDA painel creme liso; no alto, o logotipo em texto com a 1ª palavra em negrito e a 2ª em peso fino, ambas "
            "em caixa alta e espaçadas (ex.: \"MARIANA\" + \"ADVOCACIA\"), sem ícone grande; centralizado na vertical, o NOME "
            "do escritório/advogado em Playfair ~64px em 2 linhas, abaixo um rótulo em caixa alta pequena (\"ADVOGADA DE "
            "FAMÍLIA EM GOIÂNIA\", conforme o cliente), uma frase de 1-2 linhas e o botão preto retangular. METADE DIREITA: foto "
            "de AMBIENTE escura em tela cheia (object-fit cover, tons quentes, escurecida ~35%), com o MENU sobre ela no alto à "
            "direita em branco pequeno (3-4 itens) e o botão grafite \"Ligar agora\". No celular, a foto vira faixa acima do "
            "texto. 2) FAIXA DE APRESENTAÇÃO fundo creme: grade 2 colunas, à esquerda rótulo \"SOBRE\" + h2 Playfair; à direita "
            "2 parágrafos cinza e uma assinatura em Playfair itálico. 3) ÁREAS DE ATUAÇÃO fundo preto #0E0E0E, texto creme: "
            "lista editorial numerada (01, 02, 03...) em linhas largas separadas por filetes finos creme 15%, cada linha com o "
            "número pequeno, o nome da área em Playfair ~32px e uma descrição curta à direita; no hover a linha clareia e uma "
            "seta fina desliza. 4) TELA DIVIDIDA INVERTIDA: foto de ambiente à ESQUERDA (meia tela) e painel creme à direita "
            "com h2 \"Como funciona\" e 3 passos numerados em linhas com filete. 5) CITAÇÃO grande centralizada em Playfair "
            "itálico (~40px) sobre fundo creme, com aspas tipográficas enormes em cinza claro atrás. 6) PERGUNTAS FREQUENTES "
            "em 2 colunas (pergunta em Playfair, resposta em cinza), com filetes. 7) CHAMADA FINAL em painel preto de largura "
            "total: h2 creme grande, frase e botão creme com texto preto (retangular). 8) RODAPÉ creme com o logotipo em texto, "
            "colunas de links pequenos e filete superior. Muito espaço em branco, alinhamento rigoroso, nada de cartões "
            "arredondados nem sombras fortes. IMAGENS: as metades de foto usam as fotos de AMBIENTE fornecidas (com a etiqueta "
            "discreta \"Sua foto entra aqui\" no canto); sem fotos, use painel grafite com textura de grão sutil. "
            + MOVIMENTO_RICO
            + " Neste layout, em especial: no carregamento, a metade da foto se revela com uma cortina (clip-path da direita "
            "para a esquerda) enquanto o painel creme fica parado e o nome entra linha por linha por máscara (cada linha sobe "
            "de dentro de um overflow:hidden); a foto do hero faz zoom muito lento contínuo (Ken Burns) e parallax ao rolar; os "
            "filetes se desenham da esquerda para a direita (scaleX 0 → 1) ao entrar; os números 01/02/03 da lista de áreas "
            "rolam como um contador de 00 até o número (só a numeração da lista, nunca dados inventados); as fotos das telas "
            "divididas se revelam com cortina; as aspas da citação crescem e esmaecem; o botão preto tem preenchimento creme "
            "que desliza da esquerda no hover com o texto invertendo de cor; o cursor ganha um círculo fino que segue o mouse "
            "e cresce sobre links (só em telas com mouse)."
        ),
    },
    "preto_ouro": {
        "nome": "Preto e ouro",
        "direcao": (
            "LUXO minimalista. Fundo preto puro (#0A0A0A) e seções em #121212, texto #EDEDED, ouro em degradê metálico "
            "(#8C6A2F → #E6C77A → #8C6A2F) aplicado nos títulos com background-clip:text e em linhas finas. Títulos em "
            "Cinzel ou Bodoni Moda (caixa alta, espaçamento largo), corpo em Montserrat 300. Hero centralizado e silencioso: "
            "título curto, subtítulo pequeno, um único botão; atrás, uma forma abstrata dourada 3D (esferas/ondas feitas com "
            "gradientes radiais ou <canvas>) girando muito devagar, com reflexo. Muito espaço vazio. Áreas em grade de 3 "
            "colunas com bordas douradas de 1px que se acendem no hover. Divisores com ornamento fino. Fotos de ambiente, se "
            "houver, quase pretas, só como textura."
        ),
    },
    "colunas_bordo": {
        "nome": "Clássico com colunas e bordô",
        "direcao": (
            "CLÁSSICO institucional. Hero em tela cheia com foto de ambiente (se houver) em preto e branco atrás de um véu "
            "escuro, ou, sem fotos, colunas clássicas desenhadas em SVG em tons de cinza; título centralizado branco em "
            "Libre Baskerville, com um fio bordô embaixo. Depois do hero, seções CLARAS: fundo branco e #F6F3F1, texto "
            "#1F1A17, acento bordô (#7A1F2B) em títulos de seção, ícones e botões retos (cantos 4px). Corpo em Lato. Áreas de "
            "atuação em ABAS (clicar troca o conteúdo com transição suave). Faixa de 3-4 pilares (ex.: Ética, Sigilo, "
            "Atendimento próximo) com ícones finos. Bloco \"Sua foto aqui\" com moldura dupla fina. Rodapé bordô-escuro "
            "(#3D0F16)."
        ),
    },
    "bento_minimal": {
        "nome": "Minimalista em grade",
        "direcao": (
            "MODERNO e minimalista, estilo produto digital. Fundo cinza-claro (#EEF0F2), cartões brancos com cantos MUITO "
            "arredondados (28-36px), texto grafite (#111827), acento laranja-queimado (#EA580C) só em pequenos detalhes. "
            "Fonte Manrope (títulos 800 compactos, corpo 400). Hero em GRADE BENTO: um cartão grande com o título, um cartão "
            "\"Sua foto aqui\", um cartão escuro com chamada para o WhatsApp e 2-3 cartões pequenos com ícones (áreas "
            "principais). Áreas de atuação em grade bento de tamanhos variados. Cartões inclinam levemente seguindo o mouse e "
            "entram em cascata. Perguntas frequentes em acordeão. Sem fotos em tela cheia (se houver fotos de ambiente, só "
            "dentro de um cartão, com cantos arredondados)."
        ),
    },
    "marinho_cobre": {
        "nome": "Marinho e cobre",
        "direcao": (
            "SÓBRIO e acolhedor. Alterna seções azul-marinho (#14213D, texto #F5F5F0) e seções off-white (#FAF8F5, texto "
            "#1E293B); acento cobre (#B87333) em títulos pequenos, linhas e ícones. Títulos em Fraunces (semi-negrito, "
            "leve itálico nas palavras de destaque), corpo em Inter. Hero com foto de ambiente (se houver) recortada em "
            "forma DIAGONAL à direita (clip-path), título à esquerda sobre o marinho; sem fotos, painel diagonal com padrão "
            "geométrico de linhas cobre. Linha do tempo vertical \"Como funciona o atendimento\" (1. Conversa inicial, 2. "
            "Análise do caso, 3. Orientação) com linha cobre que se desenha na rolagem. Áreas em cartões com borda superior "
            "cobre. Botões retangulares com cantos 8px."
        ),
    },
}

# Tema do topo de cada estilo (escolhe efeitos de fundo que combinem) e os que são fiéis a uma referência.
for _id, _tema in {"noturno_dourado": "escuro", "corporativo_claro": "claro", "verde_lima": "escuro", "editorial_creme": "claro",
                   "preto_ouro": "escuro", "colunas_bordo": "escuro", "bento_minimal": "claro", "marinho_cobre": "escuro"}.items():
    ESTILOS[_id]["tema"] = _tema
    ESTILOS[_id]["fiel"] = _id in ("verde_lima", "editorial_creme", "noturno_dourado")


def id_do_estilo(nome: str | None) -> str | None:
    """Id do estilo a partir do nome mostrado (ex.: "Verde profundo e lima" -> "verde_lima")."""
    return next((k for k, e in ESTILOS.items() if e["nome"] == nome), None)


def ids_do_rodizio(cfg_previa: dict) -> list[str]:
    """Estilos em uso pela política: true = todos; lista = só os válidos dela; ausente/false = nenhum (usa `estilo`)."""
    escolha = cfg_previa.get("estilos")
    if escolha is True:
        return list(ESTILOS)
    if isinstance(escolha, list):
        return [e for e in escolha if e in ESTILOS]
    return []


# (rótulo, palavras-chave sem acento, estilos que combinam; o primeiro é o mais indicado)
PERFIS: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = [
    ("direito de família", ("famil", "divorc", "guarda", "pensao", "alimentos", "sucess", "inventari", "heranca", "casament",
                            "uniao estavel", "adoc", "crianca"), ("verde_lima", "editorial_creme")),
    ("previdenciário/trabalhista", ("previdenc", "aposentad", "inss", "bpc", "loas", "beneficio", "trabalhist", "trabalhador",
                                    "rescis"), ("corporativo_claro", "marinho_cobre")),
    ("empresarial", ("empresas", "empresarial", "societar", "tributar", "contrato", "compliance", "lgpd", "startup", "negocio",
                     "corporativ"), ("marinho_cobre", "corporativo_claro", "bento_minimal")),
    # "juri" com fim de palavra: senão casa com "jurídica" (toda advocacia viraria criminal)
    ("criminal", ("criminal", r"penal\b", "penalista", r"juri\b", "habeas", "flagrante"), ("preto_ouro", "noturno_dourado")),
    ("tradicional", ("tradic", "desde 19", "geracoes", "decadas", "civel", "imobiliari", "agrari", "agronegocio", "rural"),
     ("colunas_bordo", "noturno_dourado")),
    ("alto padrão", ("alto padrao", "luxo", "premium", "exclusiv", "internacional", "bilingue"), ("preto_ouro", "editorial_creme")),
    ("digital/moderno", ("online", "digital", "tecnolog", "consumidor"), ("bento_minimal", "corporativo_claro")),
]

# Preferência dita com todas as letras ("gosto de azul", "algo mais clássico"): pesa mais que o perfil.
PREFERENCIAS: list[tuple[str, tuple[str, ...]]] = [
    (r"\bazul|\bmarinho", ("corporativo_claro", "marinho_cobre")),
    (r"\bverde", ("verde_lima",)),
    (r"\bpreto|\bdourad|\bouro\b|\bluxuos", ("preto_ouro", "noturno_dourado")),
    (r"\bbordo|\bvinho", ("colunas_bordo",)),
    (r"\bbege|\bcreme|\bneutr|\beditorial|\brevista", ("editorial_creme",)),
    (r"\bminimalist|\bclean\b|\bmoderno", ("bento_minimal", "corporativo_claro")),
    (r"\bclassic|\btradicional|\bsobrio", ("colunas_bordo", "marinho_cobre")),
    (r"\bescuro|\bdark\b", ("noturno_dourado", "preto_ouro")),
    (r"\bclaro\b|\bbranco|\bleve\b", ("corporativo_claro", "editorial_creme")),
    (r"\bcobre|\bmarrom|\bterra\b", ("marinho_cobre",)),
]

# Sem perfil reconhecido: estilos que costumam servir a cada nicho (trecho do nome do nicho, sem acento).
POR_NICHO: dict[str, tuple[str, ...]] = {
    "contab": ("corporativo_claro", "bento_minimal", "marinho_cobre"),
    "odonto": ("corporativo_claro", "bento_minimal", "verde_lima"),
}


def _normalizar(texto: str | None) -> str:
    return unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()


def escolher_estilo(previa_id: int, cfg_previa: dict, perfil: str = "", preferencias: str = "",
                    nicho: str | None = None) -> tuple[str | None, str | None, str | None]:
    """(nome, direção completa, motivo). `perfil`: briefing + contexto do lead + o que o cliente escreveu;
    `preferencias`: o que o cliente escreveu + ajustes do operador (onde aparecem cores/estilo pedidos).
    Mesmas entradas = mesmo estilo: o "refazer" só troca o visual se o ajuste pedir outra cor/estilo."""
    ids = ids_do_rodizio(cfg_previa)
    if not ids:
        return None, cfg_previa.get("estilo"), None
    texto, pref = _normalizar(perfil), _normalizar(preferencias)
    pontos = {i: 0.0 for i in ids}
    motivos: dict[str, list[str]] = {i: [] for i in ids}
    for padrao, estilos in PREFERENCIAS:
        achado = re.search(padrao, pref)
        if achado:
            for e in estilos:
                if e in pontos:
                    pontos[e] += 5
                    motivos[e].append(f"pediu {achado.group(0).strip()}")
    for rotulo, chaves, estilos in PERFIS:
        # cada chave é o COMEÇO de uma palavra (regex): "famil" pega família/familiar, mas não "afamilia"
        acertos = sum(len(re.findall(r"\b" + c, texto)) for c in chaves)
        if acertos:
            for ordem, e in enumerate(estilos):
                if e in pontos:
                    pontos[e] += min(acertos, 3) + (0.5 if ordem == 0 else 0)
                    motivos[e].append(rotulo)
    melhor = max(pontos.values())
    if melhor:
        candidatos = [e for e in ids if pontos[e] == melhor]
    else:
        n = _normalizar(nicho)
        sugeridos = next((v for k, v in POR_NICHO.items() if k in n), ())
        candidatos = [e for e in sugeridos if e in pontos] or ids
    escolhido = candidatos[previa_id % len(candidatos)]
    if melhor:
        motivo = "combina com: " + ", ".join(dict.fromkeys(motivos[escolhido]))
    elif candidatos is not ids:
        motivo = "sem perfil claro: estilo comum do nicho"
    else:
        motivo = "sem perfil claro: variação"
    e = ESTILOS[escolhido]
    return e["nome"], f"{e['nome'].upper()}. {e['direcao']}\n{COMUM}", motivo


def estilo_da_previa(previa_id: int, cfg_previa: dict, perfil: str = "", preferencias: str = "",
                     nicho: str | None = None) -> tuple[str | None, str | None]:
    """(nome, direção) do estilo desta prévia; atalho de `escolher_estilo` sem o motivo."""
    nome, direcao, _ = escolher_estilo(previa_id, cfg_previa, perfil, preferencias, nicho)
    return nome, direcao
