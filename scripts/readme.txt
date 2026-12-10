python .\scripts\build_deploy_package.py --version 26.11.23.3

pscp -i "C:\tools\putty\pidock\private.ppk"  .\release\beiratio-deploy-26.11.23.2.zip* pi@192.168.1.103:/home/pi

pscp -P 2255 -i "C:\tools\putty\proxmox-dock\private.ppk"  .\release\beiratio-deploy-26.11.20.2.zip* markus@192.168.1.7:/home/markus
