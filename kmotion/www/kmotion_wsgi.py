# -*- coding: utf-8 -*-
#
# kmotion_wsgi.py - pont WSGI pour les handlers mod_python de kmotion
#
# Principe : les scripts xmlHttp_*.py de kmotion n'importent jamais mod_python ;
# ils utilisent uniquement  def index(req)  avec  req.form  (dict-like avec
# getfirst/items) et  req.filename  (pour retrouver www_dir/kmotion_dir).
# Ce shim fournit un objet req equivalent, importe les modules d'origine
# SANS modification, et route les URLs /cgi_bin/*.py vers leurs index().
#
# IMPORTANT : mod_python fournit les VALEURS de req.form en BYTES (les scripts
# kmotion comparent func == b'avail' et font os.write(fifo, val)) ; ce shim
# reproduit ce comportement : cles str, valeurs bytes.
#
# Installation (Debian 13) :
#   apt install libapache2-mod-wsgi-py3
#   a2enmod wsgi
# 1) poser ce fichier, p.ex. dans /home/shizuma/kmotion-4.5/www-new/
# 2) verifier CGI_BIN_DIR ci-dessous
# 3) vhost (remplace le bloc mod_python) :
#
#    WSGIProcessGroup kmotion
#    WSGIApplicationGroup %{GLOBAL}
#    WSGIScriptAliasMatch ^/cgi_bin/?(.*)$ /home/shizuma/kmotion-4.5/www-new/kmotion_wsgi.py
#    <Directory /home/shizuma/kmotion-4.5/www-new>
#        Options None
#        Require all granted
#    </Directory>
#
#    et en conf GLOBALE (/etc/apache2/conf-available/kmotion-wsgi.conf,
#    activee via a2enconf) :
#    WSGIDaemonProcess kmotion user=shizuma group=www-data threads=4
#
# 4) systemctl restart apache2
# Test rapide : curl -u user:pass 'http://localhost:28088/cgi_bin/xmlHttp_load.py'
#
# GPLv3+ comme le reste de kmotion.

import os
import subprocess
import sys
import traceback
import urllib.parse

# ------------------------------------------------------------------
# CONFIG - unique ligne a adapter : le dossier des handlers d'origine
# ------------------------------------------------------------------
CGI_BIN_DIR = '/home/shizuma/kmotion-4.5/www-new/www/cgi_bin'

sys.path.insert(0, CGI_BIN_DIR)

# ------------------------------------------------------------------
# os.popen3 est mort en Python 3.13 ; xmlHttp_load.py l'utilise.
# Emulation minimale via subprocess (meme semantique popen2/3).
# ------------------------------------------------------------------
def _popen3(cmd):
    p = subprocess.Popen(cmd, shell=True,
                         stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE,
                         universal_newlines=True)
    return p.stdin, p.stdout, p.stderr

os.popen3 = _popen3

# ------------------------------------------------------------------
# Imitation de l'objet 'req' de mod_python
# Cles str, VALEURS bytes (semantique mod_python attendue par les scripts :
# func == b'avail', date_.decode(), os.write(fifo, val))
# ------------------------------------------------------------------
class _Form(dict):
    """dict cles str / valeurs bytes + getfirst(), suffisant pour
    req.form['x'], .getfirst('x',''), .items() - tout ce que les
    scripts kmotion utilisent."""

    def getfirst(self, key, default=b''):
        v = self.get(key)
        if isinstance(v, list):
            return v[0] if v else default
        return default if v is None else v


class _Req(object):
    def __init__(self, environ, script_path):
        self.environ = environ
        # les scripts derivent www_dir = abspath(filename + '/../../..'),
        # donc filename doit etre le chemin reel du script, comme mod_python
        self.filename = script_path

        method = environ.get('REQUEST_METHOD', 'GET').upper()
        if method == 'POST':
            try:
                length = int(environ.get('CONTENT_LENGTH') or 0)
            except ValueError:
                length = 0
            body = environ['wsgi.input'].read(length).decode('utf-8', 'replace')
            raw = body
        else:
            raw = environ.get('QUERY_STRING', '')

        self.form = _Form()
        for key, val in urllib.parse.parse_qsl(raw, keep_blank_values=True):
            # mod_python livrait les valeurs en bytes : on encode
            self.form[key] = val.encode('utf-8')
        self.args = environ.get('QUERY_STRING', '')


# ------------------------------------------------------------------
# Chargement des modules d'origine, sans les modifier
# ------------------------------------------------------------------
_MODULE_NAMES = [
    'xmlHttp_settings_rd', 'xmlHttp_settings_wr', 'xmlHttp_feeds',
    'xmlHttp_func', 'xmlHttp_ptz', 'xmlHttp_arch', 'xmlHttp_logs',
    'xmlHttp_load', 'xmlHttp_out',
]

_modules = {}
for _name in _MODULE_NAMES:
    try:
        _modules[_name] = __import__(_name)
    except Exception:
        _modules[_name] = None
        sys.stderr.write('kmotion_wsgi: impossible de charger %s\n%s'
                         % (_name, traceback.format_exc()))


# ------------------------------------------------------------------
# Application WSGI : route /cgi_bin/<nom>.py -> <nom>.index(req)
# ------------------------------------------------------------------
def application(environ, start_response):

    script = os.path.basename(environ.get('PATH_INFO')
                              or environ.get('SCRIPT_NAME') or '')
    name = script[:-3] if script.endswith('.py') else script

    if name not in _modules:
        start_response('404 Not Found', [('Content-Type', 'text/plain')])
        return [b'']

    mod = _modules[name]
    if mod is None or not hasattr(mod, 'index'):
        start_response('500 Internal Server Error',
                       [('Content-Type', 'text/plain')])
        return [b'kmotion_wsgi: module illisible\n']

    req = _Req(environ, os.path.join(CGI_BIN_DIR, script))

    try:
        result = mod.index(req)
        status = '200 OK'
    except Exception:
        result = 'kmotion_wsgi error:\n' + traceback.format_exc()
        status = '500 Internal Server Error'

    if result is None:
        result = ''
    if isinstance(result, bytes):
        body = result
    else:
        body = str(result).encode('utf-8')

    start_response(status, [('Content-Type', 'text/plain'),
                            ('Content-Length', str(len(body)))])
    return [body]
