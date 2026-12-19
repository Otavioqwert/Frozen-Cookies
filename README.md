# Frozen Cookies

**Privacidade local sem dor de cabeça.** Navegador desktop portátil para Windows em
PySide6 / QtWebEngine — sem conta obrigatória, sem telemetria e sem precisar
configurar dezenas de flags ou menus.

Os cookies de sessão são salvos em disco apenas conforme a categoria escolhida e
ficam cifrados com uma chave mestra protegida pelo **DPAPI do Windows (`CurrentUser`)**
+ **Fernet (AES autenticado)** + compactação **LZMA**.

## Início rápido (plug-and-play)

Baixe o `FrozenCookies-Windows-x64.zip` na aba **Releases** (ou em **Actions**, para o build mais recente de `main`) e dê duplo clique nos atalhos da pasta:

| Arquivo | O que faz |
|---------|-----------|
| `Iniciar Frozen Cookies.cmd` | Abre o executável portátil (ou o Launcher, se o build ainda não existir). |
| `Abrir Launcher.cmd` | Abre a interface visual (`launcher.py`) para integridade, codecs opcionais, instalação e inicialização. |
| `Instalar e Compilar.cmd` | Instala dependências, limpa legados, roda `--selftest` e compila `dist\FrozenCookies\FrozenCookies.exe`. |
| `Criar Atalho Desktop.cmd` | Cria o atalho `Frozen Cookies.lnk` na Área de Trabalho com o ícone `frozen_cookies.ico`. |

## Segurança e escopo (sem ilusão)

- **Cookies frios**: `Fernet` (AES + autenticação) antes da compactação `LZMA`.
  Um arquivo adulterado é rejeitado; não há migração de arquivo inválido.
- **Chave mestra**: `master.key` é um blob DPAPI do Windows vinculado ao usuário atual.
  Sem a chave, os cookies não são decifrados. Não há exportação ou portabilidade entre PCs.
- **Fail-closed**: se `master.key` estiver ausente/corrompida e existirem `.lzma`,
  uma chave nova não é criada automaticamente.
- **Navegação e identidade**: apenas `http`/`https`; pop-ups criados por scripts são bloqueados;
  permissões (câmera, microfone, localização, notificações etc.) são negadas por padrão;
  erros de certificado são rejeitados e mantêm o selo vermelho `! CERTIFICADO`;
  o toast de segurança tem anti-spam por host/evento e pode ser reexibido clicando no selo HTTP(S).
- **WebGL em memória por domínio**: fica `BLOQUEADO` por padrão; ao liberar, vale apenas em memória para o host atual e volta a bloquear ao trocar de domínio (nada é persistido em disco).
- **Downloads validados (`SecurityManager`)**: sem subprocesso externo (`curl`); sanitiza nome, alerta extensões de alto risco, dupla extensão e arquivos acima do limite; reescreve o stream NTFS `Zone.Identifier` (MotW) para `[ZoneTransfer]\r\nZoneId=3\r\n`, removendo `HostUrl`, `ReferrerUrl` e `HostIpAddress` sem apagar a proteção do SmartScreen.
- **Verificação manual sem API keys**: ao concluir um download, a bolinha azul permanece ativa por +20 s e abre o gerenciador nativo com cópia rápida de **SHA-256**, links manuais confirmados (**VirusTotal**, **MalwareBazaar**, **Hybrid Analysis**) e botão local opcional **Verificar (Defender)** (`MpCmdRun.exe`).
- **Codecs de vídeo (limitação conhecida)**: os wheels PyPI de `PySide6`/`QtWebEngine` trazem apenas codecs abertos (`VP9`, `AV1`, `WebM`, `Opus`), sem `H.264/MP4`, `AAC` nem Widevine DRM. O `launcher.py` inclui a aba **Codecs (opcional)** (desativada por padrão) para apontar uma pasta FFmpeg/codecs, flags do Chromium ou player externo (ex.: `vlc.exe` / `mpv.exe`) — detectando ferramentas inclusive fora do `PATH`.
- **Senhas**: o navegador não armazena senhas de formulário em disco — apenas cookies de sessão (conforme a categoria escolhida) podem manter logins ativos enquanto o site os aceitar.
- **Limite real**: protege bem contra leitura casual em disco ou cópia da pasta para
  outro PC, mas **não** contra código malicioso já rodando dentro da mesma sessão
  logada do Windows (limite comum a navegadores locais). HTTPS protege o transporte,
  não prova que o site é legítimo.

## Build automático e Releases (GitHub Actions)

Todo `push` em `main` executa `.github/workflows/build-windows.yml` em `windows-latest`:
instala `requirements.txt`, roda `core.py --selftest` e `tests/run_offline_checks.py`
em modo offscreen, compila com `--icon frozen_cookies.ico` e publica o artefato
`FrozenCookies-Windows-x64.zip`. Ao criar uma tag `v*` (ex.: `git tag v0.1.0 && git push origin v0.1.0`),
o workflow também publica automaticamente uma **GitHub Release** com o `.zip` anexado.

## Licença

Distribuído sob **GNU Affero General Public License v3.0 (AGPL-3.0)**.

## Dados e diretórios

| Modo | Diretório de dados |
|------|--------------------|
| Execução pelo código-fonte | pasta do projeto |
| Build congelado (`FrozenCookies.exe`) | `%LOCALAPPDATA%\FrozenCookies` |
| Override explícito | variável `FROZEN_COOKIES_DATA_DIR` |

Arquivos de dados: `master.key`, `categorias.json` e `frozen_cookies/*.lzma`.

### Migrar dados existentes para o build

O script copia (sem apagar a origem), cria backup de um destino existente e
verifica SHA-256 de cada arquivo:

```powershell
python migrate_to_user_data.py
```

Destino padrão: `%LOCALAPPDATA%\FrozenCookies`.

## Executar

```powershell
python core.py
python core.py --version
python core.py --selftest    # imports, caminhos e round-trip de criptografia
$env:QT_QPA_PLATFORM='offscreen'; python core.py --smoke   # janela offscreen, URL local
```

## Compilar (Windows, one-folder)

Requisitos: Python 3.11, PySide6 6.12.1 e PyInstaller.

```powershell
python -m pip install pyinstaller
python build_windows.py
```

Resultado: `dist\FrozenCookies\FrozenCookies.exe` (modo one-folder, recomendado para
QtWebEngine) e o atalho de texto `Iniciar Frozen Cookies.cmd` na mesma pasta.
O build inclui `categorias.json` e os recursos do QtWebEngine
(`QtWebEngineProcess.exe`, `icudtl.dat`, `qtwebengine_resources*.pak`).


## Menu sanduíche, selo de identidade e rolagem

- O **menu sanduíche** (botão ☰ + painel vertical, juntos no mesmo lugar) pode ser
  **fixado em 4 cantos** com **Shift + ←/→/↑/↓**: esquerda/direita alternam o lado
  horizontal, cima/baixo alternam vertical (superior esquerda/direita,
  inferior esquerda/direita). A abertura/fechamento anima **ajustada ao canto**
  (desliza da borda correspondente + fade em 180 ms).
- O selo flutuante de identidade (`● HTTPS host`) segue o canto por padrão e pode
  ser movido livremente com **Ctrl + ←/→/↑/↓** em passos de 40 px, sempre limitado
  às bordas da janela.
- O selo anima de forma dinâmica (expande/encolhe e desliza em 200 ms) quando o
  endereço/identidade muda; mudanças rápidas convergem para o último tamanho.
- Shift/Ctrl+setas continua selecionando/editando texto na barra de endereço e em
  campos editáveis da página (os atalhos não são sequestrados nesses casos).
- Barras de rolagem das páginas ficam ocultas por CSS injetado; roda do mouse,
  teclado, toque e rolagem interna continuam funcionando normalmente.

## Testes offline

```powershell
python tests\run_offline_checks.py
```

Os testes usam diretórios temporários e `FROZEN_COOKIES_DATA_DIR`, sem abrir sites
externos nem modificar os dados reais do usuário.
