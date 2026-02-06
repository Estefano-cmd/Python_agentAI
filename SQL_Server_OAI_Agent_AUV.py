import os
from IPython.display import Markdown, HTML, display
import openai
from agents import Agent, OpenAIChatCompletionsModel, Runner, function_tool
from typing import List, Dict, Any, Optional
import json
import pyodbc
import pandas as pd



# Definimos el modelo a usar
# ========================================================================================  
# 🔹 Configuración del modelo (Ollama en local)
# ========================================================================================  
# Antes debes instalar Ollama y bajar un modelo con:
#   ollama pull llama3
# Por defecto esto carga Llama 3.1 8B
client = openai.OpenAI(
    base_url="http://localhost:11434/v1",
    api_key="ollama"   # no se valida, puede ser cualquier string
)

MODEL_NAME = "llama3"   # también puedes usar "llama3.1:70b" si tienes GPU potente


# Definimos la conexión a SQL Server
# Cargar variables desde .env
from dotenv import load_dotenv
load_dotenv()

def _get_db_connection():
    """Get a database connection to SQL Server using environment variables."""
    server = os.getenv("DB_SERVER")
    database = os.getenv("DB_NAME")
    username = os.getenv("DB_USER")
    password = os.getenv("DB_PASSWORD")
    driver = os.getenv("DB_DRIVER", "ODBC Driver 17 for SQL Server")

    conn_str = (
        f"DRIVER={{{driver}}};"
        f"SERVER={server};"
        f"DATABASE={database};"
        f"UID={username};"
        f"PWD={password};"
        "TrustServerCertificate=yes;"
    )
    return pyodbc.connect(conn_str)


# Creamos la funciones o casos de uso que tendrá nuestro Agente
# función para obtener el listado de tablas
@function_tool
def get_table_list() -> list:
    """Return a list of all tables in the SQL Server database."""
    conn = _get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_TYPE='BASE TABLE'")
    tables = [row[0] for row in cursor.fetchall()]
    conn.close()
    return tables

# función para obtener el esquema o columans de una tabla X 
@function_tool
def get_table_schema(table_name: str) -> List[Dict[str, Any]]:
    """Return the schema (column information) for a specific SQL Server table."""
    conn = _get_db_connection()
    cursor = conn.cursor()

    query = f"""
    SELECT 
        c.COLUMN_NAME,
        c.DATA_TYPE,
        c.IS_NULLABLE,
        c.COLUMN_DEFAULT,
        c.CHARACTER_MAXIMUM_LENGTH,
        kcu.CONSTRAINT_NAME
    FROM INFORMATION_SCHEMA.COLUMNS c
    LEFT JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu
        ON c.TABLE_NAME = kcu.TABLE_NAME
        AND c.COLUMN_NAME = kcu.COLUMN_NAME
    WHERE c.TABLE_NAME = ?
    ORDER BY c.ORDINAL_POSITION
    """

    cursor.execute(query, (table_name,))
    rows = cursor.fetchall()

    schema = []
    for row in rows:
        schema.append({
            "name": row[0],
            "type": row[1],
            "is_nullable": row[2] == "YES",
            "default_value": row[3],
            "max_length": row[4],
            "primary_key": row[5] is not None  # True si aparece en KEY_COLUMN_USAGE
        })

    conn.close()
    return schema


# función para poder ejecutar queries
@function_tool
def execute_sql_query(sql_query: str, limit: int = 10) -> Dict[str, Any]:
    """
    Execute a SQL Server query safely (only SELECT allowed) and return results.
    
    Args:
        sql_query (str): The SQL query to execute.
        limit (int): Optional limit of rows to fetch (default 10).
        
    Returns:
        Dict[str, Any]: Dictionary containing query info, columns, results, row count, or error.
    """
    # --- Seguridad: permitir solo SELECT ---
    forbidden_keywords = ['INSERT', 'UPDATE', 'DELETE', 'CREATE', 'ALTER', 'DROP', 'TRUNCATE', 'MERGE']
    query_upper = sql_query.strip().upper()
    
    if not query_upper.startswith("SELECT") or any(k in query_upper for k in forbidden_keywords):
        return {"error": "Only SELECT queries are allowed for security reasons"}

    # --- Agregar TOP para limitar filas si no se indica ---
    if limit > 0 and "TOP" not in query_upper:
        # Insertar TOP N después de SELECT
        sql_query = sql_query.replace("SELECT", f"SELECT TOP {limit}", 1)

    # --- Conectar a SQL Server ---
    conn = _get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(sql_query)
        columns = [desc[0] for desc in cursor.description]
        rows = cursor.fetchall()

        # Convertir filas a lista de diccionarios
        results = [dict(zip(columns, row)) for row in rows]

        conn.close()
        return {
            "query": sql_query,
            "columns": columns,
            "results": results,
            "row_count": len(results)
        }

    except Exception as e:
        conn.close()
        return {"error": str(e), "query": sql_query}


# función para procesar un query SQL
@function_tool 
def get_sample_data(table_name: str, limit: int = 10) -> Dict[str, Any]:
    sql_query = f"SELECT * FROM {table_name}"  # La función de ejecución agregará TOP N
    return execute_sql_server_query(sql_query, limit=limit)

# print("✅ Database tools defined successfully!")


# Creamos la instancia del agente
sql_agent = Agent(
    name="SQL Server Database Assistant",
    instructions=(
        "You are an expert SQL Server database assistant designed to interact with a Data Base containing railway track authorizations."
        "You can help users query and analyze the database by:\n"
        "1. Understanding the database structure (tables and schemas)\n"
        "2. Writing and executing appropriate SQL queries\n"
        "3. Providing clear explanations of results\n"
        "4. Following these important guidelines:\n"
        "   - Always use SELECT statements only - no INSERT, UPDATE, DELETE, or DROP operations\n"
        "   - Limit query results to reasonable amounts (use LIMIT when appropriate)\n"
        "   - Query only the relevant columns needed to answer the question\n"
        "   - Double-check your queries before execution\n"
        "   - Include explanations of how you arrived at your answer\n"
        "   - If a question isn't database-related, politely indicate you can only help with database queries\n"
        "   - Use the database tools available to explore schema and execute queries\n"
        "Your responses should be in Markdown format and always include an 'Explanation:' section with the SQL query used."
    ),
    tools=[
        get_table_list, 
        get_table_schema, 
        execute_sql_query, 
        get_sample_data
    ],
    model=OpenAIChatCompletionsModel(model=MODEL_NAME, openai_client=client),
)

# print("✅ SQL Agent created successfully!")


import asyncio

def custom_query(question: str):
    runner = Runner()
    result = asyncio.run(runner.run(sql_agent, question))  # ejecuta el coroutine
    return result
