import psycopg 

def get_connection():
    conn = psycopg.connect(
        host="localhost",
        port=5432,
        dbname="practice",
        user="postgres",
        password="29May2006*"
    )
    return conn