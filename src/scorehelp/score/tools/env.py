"""Configuration adapter for maintained score tools; no skill-local config file."""
import os
from scorehelp.core.settings import config
from scorehelp.paths import ROOT

def load(required=()):
    values = config(required)
    if os.environ.get('SCOREFLOW_WORK_DIR'):
        values['WORK_DIR'] = os.environ['SCOREFLOW_WORK_DIR']
    return values
