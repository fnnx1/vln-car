gcc -Wall -shared -fPIC -O3 -Wl,-z,defs,-u,gray,-u,reference,-u,estimate,-u,pack_tiles camera.c libmotion.a -ljpeg -o motion.so
