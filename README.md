# Aurora Atendimento

Caixa de entrada em português para um número do WhatsApp Business. O painel reúne busca de contatos, histórico, respostas manuais e a ficha que orienta o bot. A integração usa FastAPI, PostgreSQL e a Cloud API oficial da Meta. A interface usa HTML, CSS e JavaScript e consulta as atualizações a cada cinco segundos enquanto está visível.

## Experimentar localmente

Use Python 3.12 e um PostgreSQL persistente com um banco destinado ao aplicativo. O usuário do banco precisa poder criar schemas nesse banco. Para uma instalação local de PostgreSQL, crie um banco chamado `aurora` e um usuário com uma senha própria. Configure a URL com o usuário e a senha dessa instalação.

No PowerShell, a partir da raiz do repositório:

~~~powershell
py -3.12 -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
Copy-Item .env.example .env
.venv/Scripts/python -c "import secrets; print(secrets.token_urlsafe(40))"
~~~

No arquivo local `.env`, defina `DATABASE_URL`, `ADMIN_USER` e `ADMIN_PASSWORD` (mínimo de 16 caracteres). Gere valores independentes para `SESSION_SECRET` (mínimo de 32 caracteres) e `CRON_SECRET` com o último comando acima. Mantenha `DEMO_MODE=true` e `AI_PROVIDER=demo` para experimentar sem credenciais externas.

~~~powershell
.venv/Scripts/python -m uvicorn main:app --host 127.0.0.1 --port 8000 --no-access-log
~~~

Abra [o painel local](http://127.0.0.1:8000), entre com o usuário configurado e selecione uma conversa. A primeira operação autenticada aplica as migrações e carrega o Estúdio Aurora, uma empresa fictícia. O banco preserva alterações entre reinícios. A demonstração usa identificadores não discáveis, intercepta envios na camada de domínio e recusa webhooks externos. A prévia usa um simulador determinístico por padrão. Para testar um modelo local gratuito, selecione Ollama nas variáveis e instale o modelo. [Configuração do Ollama e da IA hospedada](docs/provedores.md)

## Operar o painel

1. Em **Dados da empresa**, preencha serviços, preços, horários e as demais informações. Em **Testar IA**, envie uma pergunta sobre o rascunho. **Salvar alterações** aplica a ficha às próximas respostas.
2. Busque o cliente por nome ou telefone. O histórico mostra a autoria e o estado de entrega. A abertura da conversa marca as mensagens como lidas.
3. **Assumir atendimento** atribui a conversa ao usuário conectado. Uma resposta manual também assume a conversa. **Devolver ao bot** habilita a automação para novas mensagens desse contato. O controle **Bot ligado/desligado** atua no número inteiro.
4. A fila continua registrando as entradas durante uma pausa. O worker valida a versão do estado e a janela de serviço imediatamente antes da transmissão. Uma reativação descarta trabalho antigo. Eventos com horário ambíguo no mesmo segundo da reativação aparecem no painel para atendimento manual.
5. Áudio, imagem e outras mídias aparecem pelo tipo, com encaminhamento humano. O aplicativo não baixa anexos. Quando falta credencial, o provedor falha ou informa limite de uso, o motivo aparece no atendimento.
6. Após 24 horas da última mensagem do cliente, o painel mostra **Aguardando nova mensagem do cliente**. Uma nova entrada reabre a janela. O servidor também verifica o prazo ao enviar. Somente texto de atendimento está implementado. [Preços do WhatsApp Business](https://whatsappbusiness.com/products/platform-pricing/)

## Conectar o número da empresa

Use um ambiente distinto da demonstração. Associe o número à WABA no app da Meta e configure `META_PHONE_NUMBER_ID`, `META_ACCESS_TOKEN`, `META_APP_SECRET`, `META_VERIFY_TOKEN`, `META_GRAPH_VERSION` e `DEMO_MODE=false`. Cadastre a URL HTTPS do aplicativo seguida de `/webhook`; assine o campo `messages` e vincule a WABA ao aplicativo. Configure a IA e salve a ficha. Comece com uma mensagem **recebida** do destinatário autorizado no número de teste, depois confira a resposta e a atualização de entrega. [Passo a passo, permissões da Meta, modelos e limites](docs/provedores.md)

## Deploy na Vercel

O ponto de entrada é `main:app`. O cron diário está em `vercel.json` e a inscrição da fila em `pyproject.toml`. Use uma conta elegível no Hobby somente para uma demonstração pessoal e não comercial. Atendimento empresarial real exige hospedagem que permita o uso comercial. O projeto não adere a planos pagos e não solicita dados de pagamento. [Regras do Hobby](https://vercel.com/docs/plans/hobby) · [FastAPI na Vercel](https://vercel.com/docs/frameworks/backend/fastapi)

1. Importe este repositório como projeto FastAPI. Conecte um PostgreSQL permanente do seu plano gratuito ao ambiente **Production**. O Neon Free informa 1 GB de armazenamento e 100 CU-horas/mês por projeto. [Limites do Neon](https://neon.com/blog/neon-free-plan-1-gb-per-project)
2. Cadastre as variáveis do exemplo na Vercel, com os valores de acesso e a URL do banco como variáveis sensíveis. Use `DEMO_MODE=true` e `AI_PROVIDER=demo` no projeto de demonstração. O esquema de demonstração é separado do esquema real. Evite conectar previews à base de atendimento.
3. Faça o deploy de produção. Após qualquer alteração nas variáveis da Vercel, publique uma nova versão. Alterações na ficha feitas pelo painel são gravadas diretamente no banco.
4. Teste `/` em uma janela privada. Após o login, alterne entre dois contatos, altere a ficha, recarregue a página e confirme o valor salvo. A sessão expira em oito horas e **Sair** a revoga no servidor.

## Webhook e processamento

A verificação GET compara o token e devolve o desafio. No POST, o servidor confere HMAC-SHA256 no corpo original, filtra o número conectado, grava mensagens e trabalhos na mesma transação e só então confirma a recepção. Identificadores da Meta têm restrição de unicidade. Recibos podem chegar repetidos ou antes do registro da saída. O painel preserva a evolução do estado de entrega.

Na Vercel, a requisição aguarda a aceitação de um aviso sem dados de cliente pela Vercel Queues. A geração de texto e a chamada à Meta ocorrem no consumidor. Uma falha de publicação devolve 503, permitindo nova tentativa do webhook sem duplicar a mensagem. O worker usa reserva com prazo no PostgreSQL. Um envio interrompido após a reserva fica sinalizado para conferência humana, pois a aceitação pela Meta pode ser incerta. Localmente o FastAPI aciona o mesmo consumidor após responder. A manutenção recupera trabalhos pendentes. [Filas Python da Vercel](https://vercel.com/kb/guide/python-and-vercel-queues)

## Retenção e manutenção

O banco usa `timestamptz`. Cada entrada tem como origem o timestamp UTC da Meta. A saída usa o instante de envio. Após **55 dias** de cada mensagem, a visão usada pelo histórico, busca e contexto da IA deixa de retorná-la. Novas mensagens do contato conservam as datas anteriores. A fila guarda referências e versões de estado. O aplicativo não persiste payload bruto, anexos, prompts compostos ou resumos.

Diariamente, às **03h15 UTC** (00h15 em Brasília), a Vercel chama `/interno/manutencao` com `Authorization: Bearer <CRON_SECRET>`. A rotina executa DELETE de mensagens e recibos expirados, remove trabalhos associados por chave estrangeira e apaga contatos sem histórico. O cron do Hobby tem precisão de uma hora. Com execução diária bem-sucedida, o conteúdo é removido do banco ativo em cerca de 56 dias, com margem antes de 60. Monitore falhas dessa rota e execute-a novamente após uma indisponibilidade. Fora da Vercel, agende a mesma chamada autenticada diariamente. Desative registros de corpos HTTP e de parâmetros SQL na infraestrutura. [Agendamentos da Vercel](https://vercel.com/docs/cron-jobs/usage-and-pricing)

No Neon Free, a janela pública de restauração pelo cliente é de **até seis horas**. A política de continuidade do provedor também menciona cópias internas e não especifica nesse documento um prazo máximo de expurgo por registro. O teste de DELETE confirma a remoção do banco ativo. Para produção com teto contratual incluindo todas as cópias, valide esse prazo com o operador do banco. Mantenha também snapshots, branches e dumps dentro da margem a partir da data original e rode a limpeza antes de reabrir um banco restaurado. Ative retenção zero no provedor hospedado de IA antes de enviar históricos reais. [Janela de restauração](https://neon.com/blog/neon-free-plan-1-gb-per-project) · [Condições da infraestrutura Neon](https://neon.com/platform-terms) · [Controles de dados da Groq](https://console.groq.com/docs/your-data)

## Executar os testes

Crie um banco de **teste** separado. A suíte cria e remove schemas temporários aleatórios nesse banco. Exemplo de execução com uma URL fictícia:

~~~powershell
.venv/Scripts/python -m pip install -r requirements-dev.txt
$env:TEST_DATABASE_URL = 'postgresql://usuario_teste:senha_ficticia@localhost:5432/aurora_testes'
.venv/Scripts/python -m pytest -q
~~~

Os testes HTTP usam o mesmo aplicativo FastAPI e PostgreSQL real. Cobrem login, assinatura e desafio, filtro por número, recebimento, busca, configuração, resposta do bot, assunção e resposta manual. Os testes do domínio exercitam concorrência, retomada, janela encerrada, reserva interrompida, atualização de entrega, isolamento por contato, expiração e exclusão física. Os transportes de Meta, Groq e Ollama são simulados na suíte. A validação com um telefone depende das credenciais e do destinatário de teste autorizados na Meta.
