import pandas as pd
import time
import random
import re
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# ---------------------------
# --- Configuração anti-detecção aprimorada ---
# ---------------------------
def configurar_driver():
    options = Options()
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-extensions")
    options.add_argument("--disable-notifications")
    options.add_experimental_option("useAutomationExtension", False)
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    # user-agent aleatório
    user_agent = random.choice([
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 13_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16 Safari/605.1.15",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
    ])
    options.add_argument(f"user-agent={user_agent}")

    driver = webdriver.Chrome(options=options)

    # Evitar sinal direto de webdriver
    try:
        driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
            "source": """
            // Remove webdriver flag
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});

            // Languages
            Object.defineProperty(navigator, 'languages', {get: () => ['pt-BR', 'pt']});

            // Plugins (falsos)
            Object.defineProperty(navigator, 'plugins', {
                get: () => [1,2,3,4,5]
            });

            // Permissions: faux for notifications etc
            const originalQuery = window.navigator.permissions.query;
            window.navigator.permissions.__proto__.query = (parameters) => (
                parameters.name === 'notifications' ?
                    Promise.resolve({ state: Notification.permission }) :
                    originalQuery(parameters)
            );

            // Overwrite webdriver property in more ways
            window.chrome = window.chrome || {};
            window.chrome.runtime = {};
            // hardwareConcurrency spoof
            Object.defineProperty(navigator, 'hardwareConcurrency', {get: () => 4});
            """
        })
    except Exception:
        # Não falhar se algum comando CDP não for aceito
        pass

    return driver

# ---------------------------
# --- Utilitários ---
# ---------------------------
def normalizar_nome(nome: str) -> str:
    """Normaliza nome para usar como chave de cache."""
    if not isinstance(nome, str):
        return str(nome)
    s = nome.strip().lower()
    s = re.sub(r'[^a-z0-9]+', ' ', s)  # remove caracteres especiais
    s = re.sub(r'\s+', ' ', s)
    return s

def limpar_e_converter_numericos(df: pd.DataFrame) -> pd.DataFrame:
    """
    Lê o DataFrame (assume as colunas como strings),
    detecta colunas que parecem números com separador de milhares '.', ou ',' como decimal,
    e realiza conversão cuidadosa.
    """
    df2 = df.copy()
    for col in df2.columns:
        # só tentar se coluna for do tipo object (strings)
        if df2[col].dtype == object:
            sample = df2[col].dropna().astype(str).head(50).tolist()
            if not sample:
                continue

            # Detecta padrões comuns:
            # 1) números com separadores de milhares com ponto: 23.000 ou 1.234.567
            thousands_dot = sum(1 for v in sample if re.match(r'^\d{1,3}(\.\d{3})+$', v))
            # 2) números com vírgula decimal: 23000,50 ou 23,5
            comma_decimal = sum(1 for v in sample if re.match(r'^\d+,\d+$', v))
            # 3) apenas dígitos possivelmente com espaços
            only_digits = sum(1 for v in sample if re.match(r'^\d+$', v))

            # Se a maioria dos exemplos bate em milhares_dot, limpar pontos
            if thousands_dot > 0 and thousands_dot >= max(comma_decimal, only_digits):
                # remove pontos (separador de milhar) e converte para int
                def conv_thousand_dot(x):
                    if pd.isna(x):
                        return x
                    s = str(x).strip()
                    # remover tudo que não é dígito, ponto ou vírgula (segurança)
                    s = re.sub(r'[^\d\.,-]', '', s)
                    s = s.replace('.', '')  # remove separador de milhar
                    s = s.replace(',', '.')  # se houver decimal com vírgula, transforma
                    try:
                        if '.' in s:
                            return float(s)
                        return int(s)
                    except Exception:
                        return x
                df2[col] = df2[col].apply(conv_thousand_dot)
                continue

            # Se maioria com vírgula decimal -> trocar vírgula por ponto
            if comma_decimal > 0 and comma_decimal >= max(thousands_dot, only_digits):
                def conv_comma_decimal(x):
                    if pd.isna(x):
                        return x
                    s = str(x).strip()
                    s = re.sub(r'[^\d\-,]', '', s)
                    s = s.replace(',', '.')
                    try:
                        if '.' in s:
                            return float(s)
                        return int(s)
                    except Exception:
                        return x
                df2[col] = df2[col].apply(conv_comma_decimal)
                continue

            # Se só dígitos -> converter para int
            if only_digits > 0 and only_digits > max(thousands_dot, comma_decimal):
                df2[col] = df2[col].astype(float).map(lambda x: int(x) if pd.notna(x) and float(x).is_integer() else x)
                continue

            # Caso contrário: deixar como estava (strings)
    return df2

# ---------------------------
# --- Função principal ---
# ---------------------------
def coletar_dados_linkedin(caminho_csv):
    # Leitura cuidadosa: forçar strings para tratar separadores manualmente
    df = pd.read_csv(caminho_csv, dtype=str, encoding='utf-8', keep_default_na=False, na_values=[''])
    if 'empresa' not in df.columns:
        raise ValueError("O CSV precisa ter uma coluna chamada 'empresa'.")

    # Cache em memória para evitar buscas repetidas na mesma execução
    cache = {}  # chave(normalizada) -> (tamanho, setor)

    driver = configurar_driver()

    tamanhos = []
    setores = []

    for nome_empresa in df['empresa']:
        chave = normalizar_nome(nome_empresa)
        try:
            # Se já temos no cache, reutiliza
            if chave in cache:
                tamanho, setor = cache[chave]
                print(f"♻️ Cache: {nome_empresa}: {tamanho} | {setor}")
                tamanhos.append(tamanho)
                setores.append(setor)
                # pequeno jitter humano
                time.sleep(random.uniform(0.2, 0.6))
                continue

            print(f"\n🔎 Buscando empresa: {nome_empresa}")

            # 1. Buscar no Google (fluxo inalterado)
            driver.get("https://www.google.com/")
            caixa = WebDriverWait(driver, 10).until(
                EC.presence_of_element_located((By.NAME, "q"))
            )

            # Simular digitação humana com pequenos delays por caractere
            caixa.clear()
            texto_busca = f"LinkedIn {nome_empresa}"
            for ch in texto_busca:
                caixa.send_keys(ch)
                time.sleep(random.uniform(0.02, 0.08))
            caixa.send_keys(Keys.RETURN)

            # 2. Pegar o primeiro resultado (mesma lógica)
            link = WebDriverWait(driver, 10).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "a h3"))
            )
            # mover mouse de forma simples para o elemento (simulação leve)
            try:
                element_parent = link.find_element(By.XPATH, "./..")
                driver.execute_script("arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});", element_parent)
                time.sleep(random.uniform(0.3, 0.8))
                element_parent.click()
            except Exception:
                link.find_element(By.XPATH, "./..").click()

            # Espera a página carregar
            time.sleep(random.uniform(1.0, 2.2))

            # 3. Extrair HTML e parsear
            soup = BeautifulSoup(driver.page_source, "html.parser")

            # 4. Extrair "Tamanho da empresa"
            tamanho_div = soup.find("div", {"data-test-id": "about-us__size"})
            if tamanho_div:
                dd = tamanho_div.find("dd")
                tamanho = dd.get_text(strip=True) if dd else "Não encontrado"
            else:
                tamanho = "Não encontrado"

            # 5. Extrair "Setor"
            setor_div = soup.find("div", {"data-test-id": "about-us__industry"})
            if setor_div:
                dd = setor_div.find("dd")
                setor = dd.get_text(strip=True) if dd else "Não encontrado"
            else:
                setor = "Não encontrado"

            print(f"✅ {nome_empresa}: {tamanho} | {setor}")

            # Armazenar no cache e listas
            cache[chave] = (tamanho, setor)
            tamanhos.append(tamanho)
            setores.append(setor)

            # Delay humano aleatório entre buscas para reduzir padrão
            time.sleep(random.uniform(0.8, 2.0))

        except Exception as e:
            print(f"⚠️ Erro com {nome_empresa}: {e}")
            tamanhos.append("Erro")
            setores.append("Erro")
            # não parar a execução; só aguardar um pouco
            time.sleep(random.uniform(0.5, 1.5))

    try:
        driver.quit()
    except Exception:
        pass

    # Adicionar novas colunas (no DataFrame original como strings)
    df["tamanho_empresa"] = tamanhos
    df["setor"] = setores

    # Antes de salvar: tentar converter colunas numéricas corretamente
    df_converted = limpar_e_converter_numericos(df)

    # Salvar com encoding utf-8-sig
    df_converted.to_csv("empresas_linkedin.csv", index=False, encoding="utf-8-sig")
    print("\n✅ Dados salvos em empresas_linkedin.csv")

    return df_converted

# Execução (quando usado como script)
if __name__ == "__main__":
    caminho = "desenvolvedor.csv"  # Seu arquivo
    coletar_dados_linkedin(caminho)
