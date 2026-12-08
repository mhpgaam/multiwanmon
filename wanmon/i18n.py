"""UI texts in English and Brazilian Portuguese."""

LANGS = ("en", "pt-BR")
LANG_NAMES = {"en": "English", "pt-BR": "Português"}

_TEXTS = {
    "en": {
        # layout
        "nav.label": "Main menu",
        "nav.status": "Status",
        "nav.wans": "WANs",
        "nav.network": "Network",
        "nav.email": "Email",
        "nav.timings": "Timings",
        "nav.account": "Account",
        "lang.label": "Language",
        "btn.logout": "Sign out",
        "btn.save": "Save",
        "btn.edit": "Edit",
        "btn.cancel": "Cancel",
        "saved": "Saved.",
        "readonly.notice": "You are viewing only. Sign in to change these settings.",
        "wans.editing": "Editing {label}",
        "err.wans.last": "At least one WAN is needed. Add another before removing this one.",
        "account.password": "Change the password",
        "field.current_password": "Current password",
        "field.new_password": "New password",
        "btn.change_password": "Change password",
        "err.password.current": "This is not the current password.",
        "account.password.changed": "Password changed. Every other browser was signed out.",
        "account.lang": "Language of this interface",
        "account.lang.help": "Kept in this browser. The language of the emails is set on the "
                             "Email page.",
        "account.forgot": "Forgotten password",
        "error.400": "Invalid request",
        "error.400.text": "The server could not understand what was sent.",
        "error.403": "Request refused",
        "error.403.text": "The form expired or did not come from this page. "
                          "Go back, reload the page and try again.",
        "error.404": "Page not found",
        "error.404.text": "There is nothing at this address.",
        "error.back": "Back to the start",
        # status
        "status.title": "Status",
        "status.summary.all_up": "All links are up",
        "status.summary.down": "Down: {names}",
        "status.summary.suspect": "Rechecking: {names}",
        "status.empty": "No WAN has been added yet.",
        "status.up_since": "Answering since {when} ({dur}).",
        "status.suspect_since": "No answer since {when} ({dur}).",
        "status.suspect_deadline": "Declared DOWN in {left} if it keeps failing.",
        "status.down_since": "No answer since {when} ({dur}).",
        "status.probe_ip": "Interface IP",
        "status.last_check": "Last test",
        "status.updated": "Updated at {time}. This page reloads every {seconds} s.",
        # sign in
        "login.title": "Sign in",
        "btn.login": "Sign in",
        "err.login": "Wrong password.",
        "login.forgot": "Forgot the password? Run this command on the host and restart the "
                        "container. You will be asked for a new password; all other settings "
                        "are kept.",
        "reset.title": "New password",
        "reset.intro": "The password was reset on the host. Choose a new one. "
                       "All other settings were kept.",
        # setup
        "setup.title": "Setup",
        "setup.steps": "Setup steps",
        "setup.step.password": "Password",
        "setup.step.network": "Network",
        "setup.step.wans": "WANs",
        "setup.step.email": "Email",
        "setup.step.timings": "Timings",
        "setup.step.enable": "Start",
        "btn.continue": "Continue",
        "btn.save_continue": "Save and continue",
        "setup.password.intro": "Choose the administrator password. It protects this interface, "
                                "and you will need it to sign in.",
        "setup.password.done": "The password is already set. "
                               "You can change it later on the Account page.",
        "field.password": "Password",
        "field.password2": "Repeat the password",
        "help.password": "At least 8 characters.",
        "btn.set_password": "Set password",
        "err.password.short": "Use at least 8 characters.",
        "err.password.mismatch": "The two passwords are different.",
        "setup.network.intro": "Choose the host interface that is cabled to the router. wanmon "
                               "attaches to it to run the tests. The addresses are entered "
                               "for each WAN, not here.",
        "field.parent": "Host interface",
        "iface.gateway": "gateway {gateway}",
        "iface.wifi": "Wi-Fi",
        "btn.save_test": "Save and test",
        "diag.title": "Checks",
        "diag.docker_socket.ok": "The Docker socket is available.",
        "diag.docker_socket.fail": "The Docker socket is not mounted. "
                                   "Add /var/run/docker.sock to the container's volumes.",
        "diag.net_admin.ok": "The container may change its network settings (NET_ADMIN).",
        "diag.net_admin.fail": "NET_ADMIN is missing. Add cap_add: [NET_ADMIN] to the container.",
        "diag.wired.ok": "The interface is wired.",
        "diag.wired.fail": "This interface is Wi-Fi, and this kind of connection does not work "
                           "over Wi-Fi. Choose a cabled interface.",
        "diag.gateway.ok": "The gateway answers through the new interface.",
        "diag.gateway.fail": "The gateway does not answer through the new interface. Either this "
                             "is the wrong interface, or the host is a virtual machine whose "
                             "hypervisor drops extra MAC addresses.",
        "setup.network.saved": "Network configured: {parent}.",
        "err.network.parent": "Choose an interface.",
        "err.network.wans_outside": "The WANs already added are outside this network. "
                                    "Remove them first.",
        "err.ip.invalid": "Type a valid IPv4 address, like 192.168.1.50.",
        "err.ip.outside": "This address is outside the chosen network ({subnet}).",
        "err.ip.gateway": "This is the gateway's address.",
        "err.ip.host": "This is the host's own address.",
        "err.ip.duplicate": "A WAN already uses this address.",
        "err.ip.in_use": "Another device on the network already answers at this address. "
                         "Choose another one.",
        "setup.wans.intro": "Add one entry for each WAN link. Each needs a free LAN address of "
                            "its own, which your router must send through that WAN only, "
                            "with no failover.",
        "field.label": "Name",
        "help.label": "Appears in the emails. Example: Fiber.",
        "field.source_ip": "Interface IP",
        "help.source_ip": "A free address in {subnet} that the router pins to this WAN.",
        "btn.add_wan": "Add WAN",
        "btn.test": "Test now",
        "btn.remove": "Remove",
        "wans.col.label": "Name",
        "wans.col.ip": "Interface IP",
        "wans.col.test": "Test",
        "wans.col.actions": "Actions",
        "wans.not_tested": "Not tested yet",
        "test.ok": "Answered: {targets}",
        "test.fail": "No answer from {targets}",
        "err.label.empty": "Type a name.",
        "err.label.long": "Use at most 32 characters.",
        "err.label.duplicate": "Another WAN already has this name.",
        "err.wans.none": "Add at least one WAN before continuing.",
        "setup.email.intro": "Where the alerts are sent. Any SMTP server that accepts a user "
                             "and a password works.",
        "field.smtp_host": "SMTP server",
        "field.smtp_port": "Port",
        "help.smtp_port": "Usually 587 with STARTTLS, or 465 with SSL/TLS.",
        "field.security": "Security",
        "security.starttls": "STARTTLS",
        "security.ssl": "SSL/TLS",
        "security.none": "None (not encrypted)",
        "field.username": "User",
        "help.username": "Leave empty for a server that needs no sign-in.",
        "field.smtp_password": "Password",
        "help.smtp_password.empty": "Stored on this server and never shown again.",
        "help.smtp_password.saved": "A password is saved. Leave empty to keep it.",
        "field.from": "Sender",
        "help.from": "Leave empty to use the user. It must be an address your provider "
                     "lets you send as.",
        "field.to": "Recipients",
        "help.to": "One address per line.",
        "field.subject_prefix": "Subject prefix",
        "field.language": "Language of the emails",
        "btn.save_send_test": "Save and send a test email",
        "email.test.ok": "Test email sent to {to}.",
        "email.test.fail": "The test email could not be sent: {error}",
        "err.required": "This field is required.",
        "err.port": "Type a port between 1 and 65535.",
        "err.choice": "Choose one of the options.",
        "err.address": "This does not look like an email address.",
        "err.to.empty": "Add at least one recipient.",
        "err.from.missing": "Type the sender's address here. It may be left empty only when the "
                            "user is an email address.",
        "err.prefix.long": "Use at most 30 characters.",
        "mail.test.subject": "Test email",
        "mail.test.body": "This is a test message from wanmon. "
                          "If you are reading it, the email alerts work.",
        "setup.timings.intro": "Each link is tested at the normal interval. When a test fails, "
                               "wanmon switches to the fast interval until the outage is "
                               "confirmed and the email is sent. Then it goes back to the normal "
                               "interval until the link answers again. The defaults suit most "
                               "networks.",
        "field.interval": "Normal test every (seconds)",
        "help.interval": "While the link is up, and again after the outage is confirmed.",
        "field.retry_interval": "Fast test every (seconds)",
        "help.retry_interval": "From the first failed test until the outage is confirmed or the "
                               "link answers.",
        "field.down_after": "Declare DOWN after (seconds)",
        "help.down_after": "How long the failure must last before the DOWN email.",
        "field.up_after": "Declare UP after (seconds)",
        "help.up_after": "How long the link must keep answering before the UP email. "
                         "0 means the first answer.",
        "field.ping_timeout": "Wait for each answer (seconds)",
        "field.timezone": "Time zone",
        "help.timezone": "For the times shown here and in the emails. Starts as the host's time "
                         "zone. Example: Europe/London.",
        "err.timezone": "Unknown time zone. Use a name such as Europe/London.",
        "field.targets": "Test addresses",
        "help.targets": "IPv4 addresses separated by commas. The link is up if any of them answers.",
        "err.number": "Type a whole number.",
        "err.positive": "Must be greater than zero.",
        "err.not_negative": "Cannot be negative.",
        "err.timings.retry": "Cannot be longer than the normal interval.",
        "err.timings.timeout": "Must be shorter than the time between retests.",
        "err.targets.empty": "Add at least one address.",
        "err.targets.invalid": "Use IPv4 addresses only, like 1.1.1.1.",
        "setup.enable.intro": "Everything is ready. Review the summary and start the monitoring.",
        "summary.network": "Network",
        "summary.wans": "WANs",
        "summary.email": "Alerts go to",
        "summary.timings": "Tests",
        "summary.timings.value": "every {interval} s; DOWN after {down_after} s of failure",
        "setup.enable.reminder": "After starting, unplug each WAN in turn and check that exactly "
                                 "the matching name goes DOWN. Repeat this whenever you change "
                                 "the router's rules or firmware.",
        "btn.start": "Start monitoring",
        # demo
        "demo.banner": "Demo mode: the network and the links are simulated.",
        "demo.link": "Demo options",
        "demo.title": "Demo options",
        "demo.intro": "This page only exists in demo mode.",
        "demo.scenarios": "What the links are doing",
        "demo.current": "current",
        "demo.all_up": "All links up",
        "demo.suspect": "The second link being rechecked (becomes DOWN after the configured time)",
        "demo.down": "The first link down",
        "demo.power_cut": "Power cut: the first and third links down",
        "demo.mixed": "The first link down and the third being rechecked",
        "demo.all_down": "All links down",
        "demo.many": "Twenty links, two down and one being rechecked",
        "demo.hints": "How the simulation behaves",
        "demo.hint.wlan0": "Interface wlan0 fails the check for being Wi-Fi.",
        "demo.hint.br0": "Interface br0 has a gateway that does not answer.",
        "demo.hint.in_use": "An address ending in .13 is already in use by another device.",
        "demo.hint.fail": "A WAN whose address ends in .66 fails \"Test now\".",
        "demo.tools": "Shortcuts",
        "demo.sample": "Skip the setup with sample settings",
        "demo.sample.need": "Set the password and sign in to use this shortcut.",
        "demo.erase": "Erase all settings and start over",
    },
    "pt-BR": {
        # layout
        "nav.label": "Menu principal",
        "nav.status": "Status",
        "nav.wans": "WANs",
        "nav.network": "Rede",
        "nav.email": "Email",
        "nav.timings": "Tempos",
        "nav.account": "Conta",
        "lang.label": "Idioma",
        "btn.logout": "Sair",
        "btn.save": "Salvar",
        "btn.edit": "Editar",
        "btn.cancel": "Cancelar",
        "saved": "Salvo.",
        "readonly.notice": "Você está só visualizando. Faça o login para alterar estas configurações.",
        "wans.editing": "Editando {label}",
        "err.wans.last": "É preciso ter pelo menos uma WAN. Adicione outra antes de remover esta.",
        "account.password": "Trocar a senha",
        "field.current_password": "Senha atual",
        "field.new_password": "Nova senha",
        "btn.change_password": "Trocar senha",
        "err.password.current": "Esta não é a senha atual.",
        "account.password.changed": "Senha trocada. Todos os outros navegadores foram deslogados.",
        "account.lang": "Idioma desta interface",
        "account.lang.help": "Fica guardado neste navegador. O idioma dos emails é escolhido na "
                             "página Email.",
        "account.forgot": "Senha esquecida",
        "error.400": "Requisição inválida",
        "error.400.text": "O servidor não entendeu o que foi enviado.",
        "error.403": "Requisição recusada",
        "error.403.text": "O formulário expirou ou não veio desta página. "
                          "Volte, recarregue a página e tente de novo.",
        "error.404": "Página não encontrada",
        "error.404.text": "Não há nada neste endereço.",
        "error.back": "Voltar ao início",
        # status
        "status.title": "Status",
        "status.summary.all_up": "Todos os links estão no ar",
        "status.summary.down": "Fora do ar: {names}",
        "status.summary.suspect": "Em verificação: {names}",
        "status.empty": "Nenhuma WAN foi adicionada ainda.",
        "status.up_since": "Respondendo desde {when} ({dur}).",
        "status.suspect_since": "Sem resposta desde {when} ({dur}).",
        "status.suspect_deadline": "Será declarado DOWN em {left} se continuar falhando.",
        "status.down_since": "Sem resposta desde {when} ({dur}).",
        "status.probe_ip": "IP da interface",
        "status.last_check": "Último teste",
        "status.updated": "Atualizado às {time}. Esta página recarrega a cada {seconds} s.",
        # sign in
        "login.title": "Login",
        "btn.login": "Login",
        "err.login": "Senha incorreta.",
        "login.forgot": "Esqueceu a senha? Rode este comando no host e reinicie o container. "
                        "Uma nova senha será pedida; todas as outras configurações são "
                        "mantidas.",
        "reset.title": "Nova senha",
        "reset.intro": "A senha foi zerada no host. Escolha uma nova. "
                       "Todas as outras configurações foram mantidas.",
        # setup
        "setup.title": "Configuração inicial",
        "setup.steps": "Etapas da configuração",
        "setup.step.password": "Senha",
        "setup.step.network": "Rede",
        "setup.step.wans": "WANs",
        "setup.step.email": "Email",
        "setup.step.timings": "Tempos",
        "setup.step.enable": "Ativar",
        "btn.continue": "Continuar",
        "btn.save_continue": "Salvar e continuar",
        "setup.password.intro": "Escolha a senha de administrador. Ela protege esta interface, "
                                "e você vai precisar dela para entrar.",
        "setup.password.done": "A senha já está definida. "
                               "Você pode trocá-la depois na página Conta.",
        "field.password": "Senha",
        "field.password2": "Repita a senha",
        "help.password": "Pelo menos 8 caracteres.",
        "btn.set_password": "Definir senha",
        "err.password.short": "Use pelo menos 8 caracteres.",
        "err.password.mismatch": "As duas senhas são diferentes.",
        "setup.network.intro": "Escolha a interface do host que está ligada por cabo ao "
                               "roteador. O wanmon se conecta a ela para fazer os testes. Os "
                               "endereços são informados em cada WAN, não aqui.",
        "field.parent": "Interface do host",
        "iface.gateway": "gateway {gateway}",
        "iface.wifi": "Wi-Fi",
        "btn.save_test": "Salvar e testar",
        "diag.title": "Verificações",
        "diag.docker_socket.ok": "O socket do Docker está disponível.",
        "diag.docker_socket.fail": "O socket do Docker não está montado. "
                                   "Adicione /var/run/docker.sock aos volumes do container.",
        "diag.net_admin.ok": "O container pode alterar a própria rede (NET_ADMIN).",
        "diag.net_admin.fail": "Falta NET_ADMIN. Adicione cap_add: [NET_ADMIN] ao container.",
        "diag.wired.ok": "A interface é cabeada.",
        "diag.wired.fail": "Esta interface é Wi-Fi, e este tipo de conexão não funciona por "
                           "Wi-Fi. Escolha uma interface cabeada.",
        "diag.gateway.ok": "O gateway responde pela nova interface.",
        "diag.gateway.fail": "O gateway não responde pela nova interface. Ou esta é a interface "
                             "errada, ou o host é uma máquina virtual cujo hipervisor descarta "
                             "endereços MAC adicionais.",
        "setup.network.saved": "Rede configurada: {parent}.",
        "err.network.parent": "Escolha uma interface.",
        "err.network.wans_outside": "As WANs já adicionadas estão fora desta rede. "
                                    "Remova-as primeiro.",
        "err.ip.invalid": "Digite um endereço IPv4 válido, como 192.168.1.50.",
        "err.ip.outside": "Este endereço está fora da rede escolhida ({subnet}).",
        "err.ip.gateway": "Este é o endereço do gateway.",
        "err.ip.host": "Este é o endereço do próprio host.",
        "err.ip.duplicate": "Uma WAN já usa este endereço.",
        "err.ip.in_use": "Outro dispositivo da rede já responde neste endereço. Escolha outro.",
        "setup.wans.intro": "Adicione uma entrada para cada link WAN. Cada uma precisa de um "
                            "endereço livre próprio na LAN, que o roteador deve encaminhar só "
                            "por aquela WAN, sem failover.",
        "field.label": "Nome",
        "help.label": "Aparece nos emails. Exemplo: Fibra.",
        "field.source_ip": "IP da interface",
        "help.source_ip": "Um endereço livre em {subnet} que o roteador prende a esta WAN.",
        "btn.add_wan": "Adicionar WAN",
        "btn.test": "Testar agora",
        "btn.remove": "Remover",
        "wans.col.label": "Nome",
        "wans.col.ip": "IP da interface",
        "wans.col.test": "Teste",
        "wans.col.actions": "Ações",
        "wans.not_tested": "Ainda não testada",
        "test.ok": "Respondeu: {targets}",
        "test.fail": "Sem resposta de {targets}",
        "err.label.empty": "Digite um nome.",
        "err.label.long": "Use no máximo 32 caracteres.",
        "err.label.duplicate": "Outra WAN já tem este nome.",
        "err.wans.none": "Adicione pelo menos uma WAN antes de continuar.",
        "setup.email.intro": "Para onde os alertas são enviados. Serve qualquer servidor SMTP "
                             "que aceite usuário e senha.",
        "field.smtp_host": "Servidor SMTP",
        "field.smtp_port": "Porta",
        "help.smtp_port": "Normalmente 587 com STARTTLS, ou 465 com SSL/TLS.",
        "field.security": "Segurança",
        "security.starttls": "STARTTLS",
        "security.ssl": "SSL/TLS",
        "security.none": "Nenhuma (sem criptografia)",
        "field.username": "Usuário",
        "help.username": "Deixe vazio para um servidor que não exige login.",
        "field.smtp_password": "Senha",
        "help.smtp_password.empty": "Fica guardada neste servidor e nunca mais é exibida.",
        "help.smtp_password.saved": "Há uma senha salva. Deixe vazio para mantê-la.",
        "field.from": "Remetente",
        "help.from": "Deixe vazio para usar o usuário. Precisa ser um endereço pelo qual o seu "
                     "provedor permite enviar.",
        "field.to": "Destinatários",
        "help.to": "Um endereço por linha.",
        "field.subject_prefix": "Prefixo do assunto",
        "field.language": "Idioma dos emails",
        "btn.save_send_test": "Salvar e enviar email de teste",
        "email.test.ok": "Email de teste enviado para {to}.",
        "email.test.fail": "Não foi possível enviar o email de teste: {error}",
        "err.required": "Este campo é obrigatório.",
        "err.port": "Digite uma porta entre 1 e 65535.",
        "err.choice": "Escolha uma das opções.",
        "err.address": "Isto não parece um endereço de email.",
        "err.to.empty": "Adicione pelo menos um destinatário.",
        "err.from.missing": "Digite aqui o endereço do remetente. Ele só pode ficar vazio quando o "
                            "usuário é um endereço de email.",
        "err.prefix.long": "Use no máximo 30 caracteres.",
        "mail.test.subject": "Email de teste",
        "mail.test.body": "Esta é uma mensagem de teste do wanmon. "
                          "Se você está lendo, os alertas por email funcionam.",
        "setup.timings.intro": "Cada link é testado no intervalo normal. Quando um teste falha, o "
                               "wanmon passa a testar no intervalo rápido até confirmar a queda "
                               "e mandar o email. Depois volta ao intervalo normal até o link "
                               "responder de novo. Os valores padrão servem para a maioria das "
                               "redes.",
        "field.interval": "Teste normal a cada (segundos)",
        "help.interval": "Com o link no ar, e de novo depois que a queda é confirmada.",
        "field.retry_interval": "Teste rápido a cada (segundos)",
        "help.retry_interval": "Do primeiro teste que falha até a queda ser confirmada ou o link "
                               "responder.",
        "field.down_after": "Declarar DOWN depois de (segundos)",
        "help.down_after": "Quanto tempo a falha precisa durar antes do email de DOWN.",
        "field.up_after": "Declarar UP depois de (segundos)",
        "help.up_after": "Quanto tempo o link precisa continuar respondendo antes do email de UP. "
                         "0 significa a primeira resposta.",
        "field.ping_timeout": "Esperar cada resposta por (segundos)",
        "field.timezone": "Fuso horário",
        "help.timezone": "Para os horários mostrados aqui e nos emails. Começa com o fuso do "
                         "host. Exemplo: America/Sao_Paulo.",
        "err.timezone": "Fuso horário desconhecido. Use um nome como America/Sao_Paulo.",
        "field.targets": "Endereços de teste",
        "help.targets": "Endereços IPv4 separados por vírgula. "
                        "O link está no ar se qualquer um responder.",
        "err.number": "Digite um número inteiro.",
        "err.positive": "Precisa ser maior que zero.",
        "err.not_negative": "Não pode ser negativo.",
        "err.timings.retry": "Não pode ser maior que o intervalo normal.",
        "err.timings.timeout": "Precisa ser menor que o tempo entre as novas tentativas.",
        "err.targets.empty": "Adicione pelo menos um endereço.",
        "err.targets.invalid": "Use apenas endereços IPv4, como 1.1.1.1.",
        "setup.enable.intro": "Está tudo pronto. Confira o resumo e inicie o monitoramento.",
        "summary.network": "Rede",
        "summary.wans": "WANs",
        "summary.email": "Alertas vão para",
        "summary.timings": "Testes",
        "summary.timings.value": "a cada {interval} s; DOWN depois de {down_after} s de falha",
        "setup.enable.reminder": "Depois de iniciar, desconecte cada WAN, uma de cada vez, e "
                                 "confira que exatamente o nome correspondente vai para DOWN. "
                                 "Repita sempre que mudar as regras ou o firmware do roteador.",
        "btn.start": "Iniciar monitoramento",
        # demo
        "demo.banner": "Modo de demonstração: a rede e os links são simulados.",
        "demo.link": "Opções da demonstração",
        "demo.title": "Opções da demonstração",
        "demo.intro": "Esta página só existe no modo de demonstração.",
        "demo.scenarios": "O que os links estão fazendo",
        "demo.current": "atual",
        "demo.all_up": "Todos os links no ar",
        "demo.suspect": "O segundo link em verificação (vira DOWN depois do tempo configurado)",
        "demo.down": "O primeiro link fora do ar",
        "demo.power_cut": "Queda de energia: o primeiro e o terceiro links fora do ar",
        "demo.mixed": "O primeiro link fora do ar e o terceiro em verificação",
        "demo.all_down": "Todos os links fora do ar",
        "demo.many": "Vinte links, dois fora do ar e um em verificação",
        "demo.hints": "Como a simulação se comporta",
        "demo.hint.wlan0": "A interface wlan0 falha na verificação por ser Wi-Fi.",
        "demo.hint.br0": "A interface br0 tem um gateway que não responde.",
        "demo.hint.in_use": "Um endereço terminado em .13 já está em uso por outro dispositivo.",
        "demo.hint.fail": "Uma WAN cujo endereço termina em .66 falha no \"Testar agora\".",
        "demo.tools": "Atalhos",
        "demo.sample": "Pular a configuração com dados de exemplo",
        "demo.sample.need": "Defina a senha e entre para usar este atalho.",
        "demo.erase": "Apagar toda a configuração e recomeçar",
    },
}


def t(lang: str, key: str, **values) -> str:
    text = _TEXTS.get(lang, _TEXTS["en"]).get(key)
    if text is None:
        text = _TEXTS["en"][key]
    return text.format(**values) if values else text


def pick(cookie_value: str | None, accept_language: str | None) -> str:
    """Language for a request: the cookie if valid, else the browser's preference, else English."""
    if cookie_value in LANGS:
        return cookie_value
    for part in (accept_language or "").split(","):
        tag = part.split(";")[0].strip().lower()
        if tag.startswith("pt"):
            return "pt-BR"
        if tag.startswith("en"):
            return "en"
    return "en"


def duration(seconds: float) -> str:
    """Compact duration, the same in both languages: 25 s, 34 min 25 s, 2 h 05 min, 3 d 2 h."""
    s = max(0, int(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    if s < 86400:
        return f"{s // 3600} h {s % 3600 // 60:02d} min"
    return f"{s // 86400} d {s % 86400 // 3600} h"
