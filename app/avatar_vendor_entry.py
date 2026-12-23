"""Linux-only adapter for the pinned vendor's compiled configuration module.

That image bakes config defaults into a .so; an INI bind alone is ineffective.
Set module attributes before importing the renderer and assert Flask binding.
"""
import os
import runpy
import sys


def main():
    os.chdir('/code');sys.path.insert(0,'/code')
    import service.config as config
    for name in ('temp_dir','result_dir','json_dir','log_path'):
        value=getattr(config,name,'')
        if not isinstance(value,str) or not value.startswith('/code/data/') or '..' in value.split('/'):
            raise RuntimeError('Unexpected vendor data path: '+name)
    config.server_ip='127.0.0.1'
    config.server_port=8383
    config.batch_size=1
    config.register_enable=0
    from flask import Flask
    original=Flask.run
    def loopback_run(self,host=None,port=None,*args,**kwargs):
        if host!='127.0.0.1' or int(port)!=8383:
            raise RuntimeError('Vendor did not accept project loopback configuration')
        return original(self,host=host,port=port,*args,**kwargs)
    Flask.run=loopback_run
    print('Project adapter: loopback=127.0.0.1:8383 batch_size=1 registration=off',flush=True)
    runpy.run_path('/code/app_local.py',run_name='__main__')


if __name__=='__main__':main()
