# Conexão com o WhatsApp e configuração da IA

## Conectar o número da empresa

1. No painel de desenvolvedores da Meta, crie um aplicativo com o caso de uso de atendimento pelo WhatsApp. Vincule o portfólio empresarial e a conta do WhatsApp Business (WABA). Em **Configuração da API**, comece pelo número de teste e adicione um destinatário de teste autorizado. Para colocar o número da empresa em produção, conclua seu cadastro, a verificação de posse, o registro na Cloud API e as exigências indicadas pela Meta para o aplicativo. [Configuração inicial da Meta](https://developers.facebook.com/documentation/business-messaging/whatsapp/get-started) · [Números empresariais](https://developers.facebook.com/documentation/business-messaging/whatsapp/business-phone-numbers/phone-numbers)
2. Configure no servidor `META_PHONE_NUMBER_ID` com o **ID do número** e `META_ACCESS_TOKEN` com o token que dá acesso a ele. O token temporário do painel atende ao primeiro teste. Para operação contínua, atribua o app e a conta ao usuário do sistema no portfólio e gere um token com as permissões correspondentes. O envio precisa de `whatsapp_business_messaging`. Para administrar a WABA e sua assinatura, use `whatsapp_business_management` e as permissões de gestão de ativos exigidas pelo fluxo escolhido. Use um token com acesso a uma única conta de mensagens nesse número. A versão padrão é `META_GRAPH_VERSION=v27.0`. [Permissões e geração de token](https://developers.facebook.com/documentation/business-messaging/whatsapp/get-started) · [Versões da Graph API](https://developers.facebook.com/documentation/development/graph-api/changelog)
3. Use uma instância de atendimento com banco próprio, `DEMO_MODE=false`, um provedor de IA configurado e HTTPS público. Copie o segredo do aplicativo para `META_APP_SECRET`. Gere um valor aleatório independente para `META_VERIFY_TOKEN`. Guarde os valores em variáveis protegidas do servidor. A Meta usa o primeiro para assinar cada notificação e o segundo para verificar o endereço. [Verificação e assinatura do webhook](https://developers.facebook.com/docs/graph-api/webhooks/getting-started/)
4. Na configuração de webhooks do aplicativo, informe `https://SEU-DOMINIO/webhook` e o mesmo token de verificação. Assine o campo `messages` do objeto `whatsapp_business_account` e vincule o aplicativo à WABA. Se necessário, use a operação oficial `POST /{WABA_ID}/subscribed_apps` com uma credencial administrativa. Esse campo traz mensagens recebidas e mudanças de estado dos envios. [Assinatura da conta](https://developers.facebook.com/documentation/business-messaging/whatsapp/reference/whatsapp-business-account/subscribed-apps-api) · [Webhooks do WhatsApp](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview)
5. No celular de teste autorizado, envie uma pergunta sobre o horário ao número conectado. Localize a conversa no painel e confira a resposta no celular. Clique em **Assumir atendimento**, envie uma segunda pergunta pelo celular e responda manualmente pelo painel. Confira a entrega e envie um áudio para testar a identificação de mídia.

A cada mensagem do cliente, a Meta abre ou renova a janela de serviço por 24 horas. A Meta informa que as mensagens de serviço são gratuitas. Este aplicativo envia somente texto dentro dessa janela. [Preços da plataforma](https://whatsappbusiness.com/products/platform-pricing/) · [Mensagens de serviço](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/send-messages)

## Testar a IA local com Ollama

Instale o Ollama na mesma máquina do backend. Baixe um modelo que caiba na memória disponível. O exemplo usa uma versão de aproximadamente 986 MB. [Instalação do Ollama](https://ollama.com/download) · [Modelos Qwen2.5](https://ollama.com/library/qwen2.5)

```console
ollama pull qwen2.5:1.5b
```

Com o serviço Ollama em execução, aplique estas variáveis no ambiente local e reinicie o backend. Use **Dados da empresa** para testar na prévia uma pergunta sobre um serviço fictício. A configuração abaixo mantém as transmissões reais desativadas.

```dotenv
DEMO_MODE=true
AI_PROVIDER=ollama
AI_MODEL=qwen2.5:1.5b
OLLAMA_URL=http://127.0.0.1:11434
```

O backend usa o endpoint local `/api/chat` e solicita uma resposta estruturada com o texto e a indicação de encaminhamento. Para a demonstração determinística sem modelo instalado, use `AI_PROVIDER=demo` e `DEMO_MODE=true`. Nesse modo, perguntas sobre preço, endereço ou horário recuperam o campo correspondente da ficha. [API de conversa do Ollama](https://docs.ollama.com/api/chat)

## Configurar a IA hospedada

No ambiente de atendimento, configure `AI_PROVIDER=groq`, `AI_MODEL=openai/gpt-oss-20b` e `GROQ_API_KEY` de uma organização no plano **Free**. Confirme a cota da organização no console antes de usar dados reais. A aplicação usa apenas inferência de texto e não altera o plano. A adesão ao plano tarifado é uma operação separada que exige meio de pagamento. [Modelo na Groq](https://console.groq.com/docs/model/openai/gpt-oss-20b) · [Condições de cobrança](https://console.groq.com/docs/billing-faqs)

Na consulta de 2 de dezembro de 2026, a tabela pública de limites mostrava para esse modelo 30 requisições por minuto, 1.000 por dia, 8.000 tokens por minuto e 200.000 tokens por dia. Os limites se aplicam à organização e o console informa a cota efetiva. Como estimativa, 50 respostas de 1.500 tokens totais consumiriam cerca de 75.000 tokens por dia, além das prévias do painel. Rajadas de perguntas, fichas extensas ou históricos longos podem esgotar o limite por minuto antes do diário. Uma resposta HTTP 429 encaminha a conversa ao atendimento humano e o motivo fica visível no painel. [Cotas públicas](https://console.groq.com/docs/rate-limits) · [Cota da organização](https://console.groq.com/settings/limits)

Antes de usar conversas reais, ative **Zero Data Retention** para inferência nos controles de dados da organização. A Groq informa que, com a configuração padrão, situações de investigação ou falha técnica podem registrar conteúdo por até 30 dias. A retenção é contada pelo provedor a partir da requisição e pode afetar até mensagens antigas reenviadas como contexto. O modo de retenção zero evita essa cópia. A aplicação envia a ficha, a mensagem atual e até dez mensagens recentes válidas do mesmo contato. Credenciais ausentes, respostas inválidas ou indisponibilidade interrompem o envio automático. [Retenção e controles de dados da Groq](https://console.groq.com/docs/your-data)
