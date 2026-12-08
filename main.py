"""Run the seller assistant: python main.py"""
import uvicorn

from seller_assistant.config import get_settings

if __name__ == "__main__":
    s = get_settings()
    uvicorn.run("seller_assistant.main:app", host=s.host, port=s.port, reload=s.debug)
