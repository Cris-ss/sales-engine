# App de desktop (Sales Engine.exe)

Janela própria (WebView2, já vem no Windows 11) com a mesma interface da API. **Toda vez que abre**, roda
`scripts/iniciar-sistema.ps1` (PostgreSQL local → PM2 com API, worker, gateway e prévias; só sobe o que estiver parado,
nunca reinicia o que já roda). Se a API já responde, a interface aparece na hora e o script roda por trás; senão a tela
de carregamento mostra o progresso até a API responder. **Fechar a janela não derruba nada**: o bot continua recebendo
mensagens. Para parar tudo, use a tela **Sistema**.

**Vigia** (com a janela aberta): a cada minuto confere banco/API e os processos. Se algo caiu **sem você mandar**
(banco ou API fora, processo em erro porque o PM2 desistiu, ou que sumiu do PM2), roda o script de novo. Processo que
você **parou** pela tela Sistema continua parado.

Os programas que o app abre não herdam a pasta de DLLs do `.exe` (`sem_pasta_de_dlls_do_app`): antes o PostgreSQL
ligado pelo app carregava a `VCRUNTIME140.dll` de `desktop\dist`, ficava preso a ela e impedia gerar o `.exe` de novo
com o banco no ar. Se o build falhar com "Acesso negado" em `VCRUNTIME140.dll`, reinicie o PostgreSQL uma vez (ou o PC)
e gere de novo.

## Usar

Duplo clique no atalho **Sales Engine** da Área de Trabalho
(aponta para `desktop\dist\SalesEngine\SalesEngine.exe`).

Se algo falhar, a própria janela mostra a saída do script e um botão "tentar de novo". Logs:

- `%USERPROFILE%\SalesEngine\launcher.log`: o que o launcher fez
- `%USERPROFILE%\SalesEngine\iniciar-sistema.log`: saída da última inicialização

## Gerar o .exe de novo

Só é preciso quando `desktop/app.py` mudar. Mudanças na interface web (`web/`) ou no backend **não** exigem
novo .exe: basta `npm run build` em `web/` e reiniciar a API.

Primeira vez (cria o ambiente só do launcher, separado do `.venv` do projeto):

```powershell
py -3.11 -m venv desktop\.venv
desktop\.venv\Scripts\python -m pip install pywebview==6.2.1 pyinstaller==6.22.3 pillow==12.0.0
```

Depois, sempre:

```powershell
powershell -ExecutionPolicy Bypass -File desktop\build.ps1
```

Gera o ícone, o .exe em `desktop\dist\SalesEngine\` e recria o atalho na Área de Trabalho.
O .exe precisa ficar dentro da pasta do projeto: ele acha o sales-engine subindo as pastas a partir de si.
