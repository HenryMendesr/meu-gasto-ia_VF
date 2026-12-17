# Minha Carteira

PWA multiusuário para controlar gastos, renda, voucher, limites mensais, cartões, dívidas e investimentos. Publicado na Vercel com API Python (FastAPI) e PostgreSQL no Neon. Nenhuma credencial fica no navegador ou no GitHub.

## Estrutura

- `api/index.py`: API FastAPI. `app.py` a reexporta para a Vercel.
- `src/*.py`: regras de negócio e persistência (`cloud_storage.py` PostgreSQL/Neon, `storage.py` SQLite para testes e desenvolvimento, `runtime_storage.py` escolhe pelo `DATABASE_URL`).
- `src/*.html`, `*.css`, `*.js`: partes da interface, reunidas por `src/build_dashboard.py` e `src/focus_layout.py`.
- `templates/index.html`: página gerada pelo build. **Não edite à mão.** `templates/auth.html` é a tela de login.
- `public/`: CSS base, ícones, manifesto e service worker da PWA.
- `scripts/`: verificação do JavaScript gerado e migração do SQLite antigo.
- `tests/`: testes Python e do simulador de investimentos.
- `docs/`: [funcionalidades](docs/FUNCIONALIDADES.md), [piloto e operação](docs/PILOT.md) e [perfil do investidor](docs/investor-profile.md).
- `vercel.json`: função, cabeçalhos de segurança e CSP.

## Publicação na Vercel

Um push na `main` publica em produção. Confira em **Vercel → Settings → Git** que a branch de produção é `main`.

Na primeira publicação, cadastre em **Settings → Environment Variables** (Production, Preview e Development):

- `DATABASE_URL`: conexão com pooling fornecida pelo Neon.
- `APP_PASSWORD`: compatibilidade com a versão anterior; depois de configurar `REGISTRATION_CODE` e criar sua conta, pode ser removida.
- `REGISTRATION_CODE`: código privado compartilhado somente com familiares e amigos autorizados.
- `SESSION_SECRET`: valor aleatório longo usado para assinar as sessões.

Não use os valores de `.env.example`; ele contém somente exemplos. A Vercel fornece HTTPS automaticamente.

## Migrar dados do SQLite antigo (uma vez)

O banco SQLite local está ignorado pelo Git e nunca é enviado à Vercel. Para transferir os dados existentes uma única vez, defina `DATABASE_URL` somente no terminal local e execute:

```bash
python3 scripts/migrate_to_neon.py --email seu-email@exemplo.com
```

Crie sua conta no aplicativo antes de executar o comando. O script cancela a operação se encontrar gastos nessa conta no Neon, evitando duplicidade. A conexão nunca deve ser adicionada a arquivos versionados.

## Desenvolvimento

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m unittest discover -s tests -q
node --test tests/investment_simulator.test.js
SANITIZE_BUILD=1 python3 src/build_dashboard.py   # regenera templates/index.html sem dados locais
python3 scripts/check_dashboard.py                # valida o JavaScript gerado
```

Ao alterar a interface, edite os arquivos de `src/` e rode o build; o resultado precisa ser commitado junto.

A interface usa um tema escuro com navegação lateral no computador e inferior no celular.

- **Cores:** todas as cores vêm dos tokens em `:root` no início de `public/app.css` (superfícies, texto, verde para entradas e resultados positivos, vermelho para saídas e perdas, âmbar para atenção). Os demais arquivos CSS usam apenas `var(--token)`; para mudar a paleta, altere só esses tokens.
- **Camada visual:** `src/theme.css` é carregado por último e padroniza cartões, botões, campos, tabelas, seções recolhíveis e a navegação.
- **Início:** `src/overview.html`, `src/overview.css` e `src/overview.js` formam o painel somente leitura (sobra do mês, ritmo de gastos, limites, categorias, últimos seis meses, investimentos e compromissos).
- **Ordem das abas:** `src/focus_layout.py` coloca primeiro os números e gráficos de cada aba, move guias, resumo do dia e históricos para seções recolhíveis e monta a aba Cartões (`src/cards_overview.*`).

Os mesmos checks rodam no GitHub Actions a cada push (`.github/workflows/checks.yml`).

## Segurança

- Banco Neon acessado somente pela API, usando `DATABASE_URL` secreta.
- Cookie de sessão `HttpOnly`, `Secure` e `SameSite=Strict`.
- Contas individuais com senha derivada por PBKDF2 e cadastro protegido por código de convite.
- Limite de tentativas repetidas de login e de código de convite.
- Cada consulta filtra os dados pelo proprietário autenticado.
- Requisições de alteração vindas de outros sites são bloqueadas.
- Sessões assinadas e válidas por 30 dias.
- Textos importados e cadastrados são neutralizados antes de entrar no HTML.
- Nenhuma senha, token ou chave no JavaScript.
- APIs e página principal protegidas por autenticação.
- Respostas financeiras com cache desativado.
- Arquivos `.env`, banco SQLite e configuração da Vercel ignorados pelo Git.
