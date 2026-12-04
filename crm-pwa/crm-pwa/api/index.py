import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from crm_app import app  # Vercel ejecuta este objeto WSGI
