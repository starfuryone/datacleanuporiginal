#!/bin/bash
set -euo pipefail

# DataCleanup Quick Setup Script
# API Repository: https://github.com/starfuryone/datacleanuporiginal.git
# Landing Repository: https://github.com/starfuryone/datacleanup-landing.git

echo "🚀 DataCleanup API Quick Setup"
echo "API Repository: https://github.com/starfuryone/datacleanuporiginal.git"
echo "Landing Repository: https://github.com/starfuryone/datacleanup-landing.git"
echo ""

# Check if we're in the right directory
if [[ ! -f "src/main.py" ]]; then
    echo "❌ Error: This doesn't appear to be the DataCleanup API repository"
    echo "   Expected to find src/main.py"
    echo "   Make sure you're in the datacleanuporiginal directory"
    exit 1
fi

echo "✅ DataCleanup API repository detected"

# Make scripts executable
echo "🔧 Setting up permissions..."
find . -name "*.sh" -type f -exec chmod +x {} \; 2>/dev/null || true

# Create necessary directories
echo "📁 Creating directories..."
mkdir -p /tmp/datacleanup/{work,reports,bundles} 2>/dev/null || true

# Check if .env exists, if not copy from example
if [[ ! -f ".env" ]]; then
    if [[ -f ".env.example" ]]; then
        echo "📝 Creating .env from example..."
        cp .env.example .env
        echo "⚠️  Please edit .env with your actual DigitalOcean Spaces credentials:"
        echo "   - AWS_ACCESS_KEY_ID"
        echo "   - AWS_SECRET_ACCESS_KEY" 
        echo "   - SPACES_BUCKET"
    else
        echo "⚠️  No .env.example found, you'll need to create .env manually"
    fi
else
    echo "✅ .env file already exists"
fi

# Check for Python and virtual environment
if command -v python3 >/dev/null 2>&1; then
    echo "✅ Python 3 found"
    
    # Check if virtual environment exists
    if [[ ! -d "venv" ]]; then
        echo "📦 Creating Python virtual environment..."
        python3 -m venv venv
        echo "✅ Virtual environment created"
    fi
    
    # Activate virtual environment and install dependencies
    echo "📥 Installing Python dependencies..."
    source venv/bin/activate
    
    if pip install -r requirements.txt >/dev/null 2>&1; then
        echo "✅ Python dependencies installed"
    else
        echo "⚠️  Error installing dependencies - check requirements.txt"
    fi
else
    echo "⚠️  Python 3 not found - you'll need to install it manually"
fi

# Validate setup if script exists
if [[ -f "deployment/validate-setup.sh" ]]; then
    echo ""
    echo "🔍 Running setup validation..."
    if ./deployment/validate-setup.sh; then
        echo "✅ Setup validation passed"
    else
        echo "⚠️  Some validation checks failed - review above output"
    fi
elif [[ -f "validate-setup.sh" ]]; then
    echo ""
    echo "🔍 Running setup validation..."
    if ./validate-setup.sh; then
        echo "✅ Setup validation passed"
    else
        echo "⚠️  Some validation checks failed - review above output"  
    fi
fi

# Test application loading
if [[ -f "venv/bin/python" ]]; then
    echo ""
    echo "🧪 Testing application..."
    if venv/bin/python -c "from src.main import app; print('✅ FastAPI application loads successfully')" 2>/dev/null; then
        echo "✅ Application test passed"
    else
        echo "⚠️  Application test failed - check your .env configuration"
    fi
fi

echo ""
echo "🎉 API Setup complete!"
echo ""
echo "Next steps:"
echo "1. Edit .env with your DigitalOcean Spaces credentials:"
echo "   nano .env"
echo ""
echo "2. For local development:"
echo "   source venv/bin/activate"
echo "   uvicorn src.main:app --reload"
echo "   # API will be available at: http://localhost:8000"
echo ""
echo "3. For production deployment:"
echo "   ./deployment/secure-deploy.sh setup    # One-time server setup"
echo "   ./deployment/secure-deploy.sh deploy   # Deploy application"
echo ""
echo "4. Run tests:"
echo "   ./testing/smoke-tests.sh                # Basic tests"
echo "   ./testing/smoke-tests.sh --negative --rate-limit  # Comprehensive tests"
echo ""
echo "Repository Information:"
echo "📦 API: https://github.com/starfuryone/datacleanuporiginal"
echo "🌐 Landing: https://github.com/starfuryone/datacleanup-landing" 
echo "📚 Docs: README-DEPLOYMENT.md and docs/SECURITY.md"
echo ""
echo "🔗 Health check: http://localhost:8000/healthz"
echo "📖 API docs: http://localhost:8000/docs"
