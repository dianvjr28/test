import sys
sys.path.insert(0, "/home/claude/lms_project/lms_final (1)/lms_final")
from administration_config.settings import *
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': '/tmp/demo_db.sqlite3',
    }
}
ALLOWED_HOSTS = ['testserver', 'localhost', '127.0.0.1']
MEDIA_ROOT = '/tmp/demo_media'
