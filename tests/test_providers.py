import io
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from atendimento import providers


PROFILE = {"nome": "Oficina de Papel", "tom": "cordial", "precos": "Caderno por R$ 18."}


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for key in ("AI_PROVIDER", "AI_MODEL", "GROQ_API_KEY", "OLLAMA_URL", "META_ACCESS_TOKEN",
                    "META_PHONE_NUMBER_ID", "META_GRAPH_VERSION"):
            os.environ.pop(key, None)
        os.environ["DEMO_MODE"] = "true"
        self.open = self.enterContext(patch("urllib.request.OpenerDirector.open"))
        self.open.side_effect = AssertionError("A demonstração tentou acessar um serviço externo.")

    def response(self, payload):
        self.open.side_effect = None
        self.open.return_value = io.BytesIO(json.dumps(payload).encode())

    def test_simulacao_consulta_ficha_atual_e_bloqueia_envio_real(self):
        first, handoff = providers.answer(PROFILE, [], "Qual o preço?")
        second, _ = providers.answer({**PROFILE, "precos": "Caderno por R$ 24."}, [], "Quanto custa?")
        self.assertIn("R$ 18", first)
        self.assertIn("R$ 24", second)
        self.assertFalse(handoff)
        self.assertTrue(providers.send_text("contato-sintetico", "Olá").startswith("demo."))

    def test_demo_bloqueia_groq_mesmo_com_chave(self):
        os.environ.update(AI_PROVIDER="groq", GROQ_API_KEY="ficticia")
        with self.assertRaises(providers.ProviderError):
            providers.answer(PROFILE, [], "Olá")

    def test_producao_recusa_simulador_e_groq_sem_credencial(self):
        os.environ.update(DEMO_MODE="false", AI_PROVIDER="demo")
        with self.assertRaises(providers.ProviderError):
            providers.answer(PROFILE, [], "Olá")
        os.environ["AI_PROVIDER"] = "groq"
        with self.assertRaisesRegex(providers.ProviderError, "credencial"):
            providers.answer(PROFILE, [], "Preciso de um orçamento")

    def test_pedido_explicito_encaminha_mesmo_sem_modelo(self):
        os.environ.update(DEMO_MODE="false", AI_PROVIDER="groq")
        _, handoff = providers.answer(PROFILE, [], "Quero falar com uma pessoa, por favor.")
        self.assertTrue(handoff)

    def test_groq_envia_contexto_separado_e_interpreta_encaminhamento(self):
        os.environ.update(DEMO_MODE="false", AI_PROVIDER="groq", GROQ_API_KEY="ficticia")
        body = json.dumps({"resposta": "Vou chamar a equipe.", "encaminhar": True})
        self.response({"choices": [{"message": {"role": "assistant", "content": body}}]})
        reply = providers.answer(PROFILE, [{"role": "cliente", "text": "Gostei do caderno."}], "E a capa?")
        self.assertEqual(reply, ("Vou chamar a equipe.", True))
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.groq.com/openai/v1/chat/completions")
        messages = json.loads(request.data)["messages"]
        self.assertIn("Oficina de Papel", messages[0]["content"])
        self.assertIn("cordial", messages[0]["content"])
        self.assertIn("Caderno por R$ 18.", messages[1]["content"])
        self.assertIn("Gostei do caderno.", messages[2]["content"])
        self.assertEqual(messages[-1], {"role": "user", "content": "E a capa?"})

    def test_ollama_local_usa_modelo_escolhido_sem_enviar_mensagem_real(self):
        os.environ.update(AI_PROVIDER="ollama", AI_MODEL="qwen2.5:1.5b")
        self.response({"message": {"content": '{"resposta":"R$ 18.","encaminhar":false}'}})
        self.assertEqual(providers.answer(PROFILE, [], "Qual o preço?"), ("R$ 18.", False))
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/chat")
        self.assertEqual(json.loads(request.data)["model"], "qwen2.5:1.5b")
        self.assertTrue(providers.send_text("demo", "Olá").startswith("demo."))

    def test_resposta_invalida_groq_gera_erro_sem_texto_privado(self):
        os.environ.update(DEMO_MODE="false", AI_PROVIDER="groq", GROQ_API_KEY="ficticia")
        self.response({"choices": [{"message": {"content": "conteúdo de teste reservado"}}]})
        with self.assertRaises(providers.ProviderError) as caught:
            providers.answer(PROFILE, [], "Bom dia")
        self.assertNotIn("reservado", str(caught.exception))

    def test_cota_encerrada_tem_motivo_seguro_e_uma_unica_chamada(self):
        os.environ.update(DEMO_MODE="false", AI_PROVIDER="groq", GROQ_API_KEY="ficticia")
        self.open.side_effect = HTTPError("https://example.invalid", 429, "reservado", {}, io.BytesIO())
        with self.assertRaisesRegex(providers.ProviderError, "limite") as caught:
            providers.answer(PROFILE, [], "Qual o preço?")
        self.assertNotIn("reservado", str(caught.exception))
        self.assertEqual(self.open.call_count, 1)

    def test_envio_meta_somente_texto_para_identificador_do_contato(self):
        os.environ.update(DEMO_MODE="false", META_PHONE_NUMBER_ID="123", META_ACCESS_TOKEN="ficticio")
        self.response({"messaging_product": "whatsapp", "messages": [{"id": "wamid.exemplo"}]})
        self.assertEqual(providers.send_text("00000000000", "Seu pedido ficou pronto."), "wamid.exemplo")
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://graph.facebook.com/v27.0/123/messages")
        payload = json.loads(request.data)
        self.assertEqual(payload["type"], "text")
        self.assertEqual(payload["to"], "+00000000000")
        self.assertEqual(payload["text"]["body"], "Seu pedido ficou pronto.")
        self.assertNotIn("template", payload)

    def test_envia_por_id_empresarial_quando_numero_esta_oculto(self):
        os.environ.update(DEMO_MODE="false", META_PHONE_NUMBER_ID="123", META_ACCESS_TOKEN="ficticio")
        self.response({"messages": [{"id": "wamid.sintetico"}]})
        providers.send_text("BR.000", "Olá.")
        payload = json.loads(self.open.call_args.args[0].data)
        self.assertEqual(payload["recipient"], "BR.000")
        self.assertNotIn("to", payload)

    def test_versao_grafica_invalida_falha_antes_da_rede(self):
        os.environ.update(DEMO_MODE="false", META_PHONE_NUMBER_ID="123", META_ACCESS_TOKEN="ficticio",
                          META_GRAPH_VERSION="../v27.0")
        with self.assertRaises(providers.ProviderError):
            providers.send_text("00000000000", "Oi")

    def test_limite_de_texto_inclui_espacos_transmitidos(self):
        with self.assertRaises(providers.ProviderError):
            providers.send_text("demo", "Oi" + " " * 4096)
