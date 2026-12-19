# Frozen Cookies

Navegador desktop local, focado em privacidade, construído com PySide6 / QtWebEngine.
Os cookies de sessão são salvos em disco apenas conforme o perfil escolhido e ficam
cifrados com uma chave mestra protegida pelo DPAPI do Windows (CurrentUser).

## Início rápido (plug-and-play)

Basta clicar duas vezes nos atalhos na pasta do projeto:

| Arquivo | O que faz |
|---------|-----------|
| `Iniciar Frozen Cookies.cmd` | Abre o executável portátil (ou o Launcher, se o build ainda não existir). |
| `Abrir Launcher.cmd` | Abre a interface visual (`launcher.py`) para integridade, instalação e inicialização. |
| `Instalar e Compilar.cmd` | Instala dependências, limpa legados, roda `--selftest` e compila `dist\FrozenCookies\FrozenCookies.exe`. |

## Segurança e escopo

- **Cookies frios**: `Fernet` (AES + autenticação) antes da compactação `LZMA`.
  Um arquivo adulterado é rejeitado; não há migração de arquivo inválido.
- **Chave mestra**: `master.key` é um blob DPAPI do Windows vinculado ao usuário atual.
  Sem a chave, os cookies não são decifrados. Não há exportação ou portabilidade entre PCs.
- **Fail-closed**: se `master.key` estiver ausente/corrompida e existirem `.lzma`,
  uma chave nova não é criada automaticamente.
- **Navegação**: apenas `http`/`https`; pop-ups criados por scripts são bloqueados;
  downloads são cancelados por padrão; permissões (câmera, microfone, localização,
  notificações etc.) são negadas por padrão; erros de certificado são rejeitados e
  sinalizados no indicador visual.
- **Aviso**: HTTPS protege o transporte, mas não prova que o site é legítimo.
- **Senhas e artefatos legados**: o armazenamento de credenciais de formulário
  (`salvar_credencial` / `*.enc`) e `salt.bin` foram descontinuados por risco de
  exposição local. Use `cookie_manager.limpar_artefatos_legados()` para remover
  resíduos legados. Cookies de sessão podem manter o login enquanto o site os aceitar.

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
