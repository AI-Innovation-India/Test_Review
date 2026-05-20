"""
Azure OpenAI configuration and client setup.
Supports both Azure OpenAI and local development with standard OpenAI.
"""

import os
from typing import Optional
from dotenv import load_dotenv


class AzureOpenAIConfig:
    """Configuration for Azure OpenAI connection."""
    
    def __init__(self):
        load_dotenv()
        
        # Azure OpenAI settings
        self.api_key: str = os.getenv("AZURE_OPENAI_API_KEY", "")
        self.api_version: str = os.getenv("AZURE_OPENAI_API_VERSION", "2024-02-15-preview")
        self.azure_endpoint: str = os.getenv("AZURE_OPENAI_ENDPOINT", "")
        self.deployment_name: str = os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME", "gpt-4")
        
        # Optional: Azure DevOps settings (for pulling V1 tests)
        self.ado_org_url: str = os.getenv("AZURE_DEVOPS_ORG_URL", "")
        self.ado_project: str = os.getenv("AZURE_DEVOPS_PROJECT", "")
        self.ado_pat_token: str = os.getenv("AZURE_DEVOPS_PAT", "")
        
        # Test app credentials (staging)
        self.test_username: str = os.getenv("QA_USERNAME", "")
        self.test_password: str = os.getenv("QA_PASSWORD", "")
        self.test_env: str = os.getenv("TEST_ENV", "staging")
    
    def validate(self) -> tuple[bool, Optional[str]]:
        """Validate configuration is complete."""
        if not self.api_key:
            return False, "AZURE_OPENAI_API_KEY not set"
        if not self.azure_endpoint:
            return False, "AZURE_OPENAI_ENDPOINT not set"
        if not self.deployment_name:
            return False, "AZURE_OPENAI_DEPLOYMENT_NAME not set"
        return True, None
    
    def get_llm_kwargs(self) -> dict:
        """Get kwargs for LangChain AzureChatOpenAI client."""
        return {
            "api_key": self.api_key,
            "api_version": self.api_version,
            "azure_endpoint": self.azure_endpoint,
            "deployment_name": self.deployment_name,
            "temperature": 0.0,
            "model_kwargs": {
                "max_tokens": 4096,
            },
        }


def get_config() -> AzureOpenAIConfig:
    """Get global configuration instance."""
    return AzureOpenAIConfig()
