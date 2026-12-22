"""PYNQ Z1 benchmark only. No serial port or network service."""
import ctypes as ct
import json
import time
from pathlib import Path
import numpy as np
from pynq import Overlay, allocate, Clocks
from pynq.overlays.base import BaseOverlay

now = time.monotonic
lib = ct.CDLL("./motion.so")
ptr = ct.c_void_p
for name, n in [('gray',2),('pack_tiles',3),('reference',2),('estimate',2),('grab',3)]:
    fn = getattr(lib,name)
    fn.argtypes = [ptr]*n
    fn.restype = ct.c_int if name=='grab' else None
raw, stamp, seq = ptr(), ct.c_int64(), ct.c_uint32()
def grab():
    if lib.grab(ct.byref(raw),ct.byref(stamp),ct.byref(seq)):
        raise RuntimeError('V4L2')
    return stamp.value/1e6, seq.value

def overlay(path,ni,no):
    ol=Overlay(str(Path(path).resolve()))
    if Clocks.fclk0_mhz>75.01:
        Clocks.fclk0_mhz=70
    print('MHz',Clocks.fclk0_mhz)
    dma=ol.dma
    src=allocate((ni,),dtype=np.uint32)
    dst=allocate((no,),dtype=np.int32)
    def run():
        dma.recvchannel.transfer(dst)
        dma.sendchannel.transfer(src)
        end=now()+2
        while not (dma.sendchannel.idle and dma.recvchannel.idle):
            if now()>end:
                dma.write(0,4)
                raise TimeoutError('DMA')
        dma.sendchannel.wait()
        dma.recvchannel.wait()
    return src,dst,run

def report(name,rows):
    start,end=rows[0]['begin'],rows[-1]['end']
    n=len(rows)
    result=dict(n=n,hz=n/(end-start),skipped=rows[-1]['seq']-rows[0]['seq']+1-n)
    for k in rows[0]:
        if k not in ['begin','end','seq']:
            result[k]=np.round(np.percentile([r[k] for r in rows],[50,95]),3).tolist()
    with open(name+'.json','w') as f:
        json.dump(rows,f)
    print(name,json.dumps(result))

def motion():
    src,dst,run=overlay('vision.bit',19200,8112)
    ref=np.empty(8112,np.int32)
    state=np.zeros(3,np.int32)
    a=np.random.RandomState(42).randint(0,256,(120,160),dtype=np.uint8)
    for x,y in [(0,0),(3,-2),(-4,5)]:
        b=np.roll(a,(y,x),(0,1))
        lib.pack_tiles(a.ctypes.data,b.ctypes.data,src.ctypes.data)
        run()
        lib.reference(src.ctypes.data,ref.ctypes.data)
        np.testing.assert_array_equal(np.asarray(dst),ref)
        lib.estimate(dst.ctypes.data,state.ctypes.data)
        print('synthetic',x,y,state,'costs matched',ref.size)
        assert tuple(state)==(x,y,48)
    for mode in ['pl','arm']:
        rows=[]
        for i in range(110):
            t=now()
            ts,s=grab()
            g=now()
            lib.gray(raw,b.ctypes.data)
            h=now()
            lib.pack_tiles(a.ctypes.data,b.ctypes.data,src.ctypes.data)
            p=now()
            if mode=='pl':
                run()
            else:
                lib.reference(src.ctypes.data,dst.ctypes.data)
            d=now()
            lib.estimate(dst.ctypes.data,state.ctypes.data)
            e=now()
            if i==5:
                pixels=np.ctypeslib.as_array(ct.cast(raw,ct.POINTER(ct.c_uint8)),(614400,))
                avg=pixels[::2].reshape(120,4,160,4).sum((1,3))//16
                np.testing.assert_array_equal(avg[::-1,::-1],b)
                print('rot180 verified, Y mean/std',round(float(b.mean()),2),round(float(b.std()),2))
                if mode=='pl':
                    lib.reference(src.ctypes.data,ref.ctypes.data)
                    np.testing.assert_array_equal(np.asarray(dst),ref)
                    print('live costs matched',ref.size)
            a,b=b,a
            if i>=10:
                rows.append(dict(begin=t,end=e,seq=s,wait=(g-t)*1000,gray=(h-g)*1000,
                    pack=(p-h)*1000,match=(d-p)*1000,reduce=(e-d)*1000,
                    compute=(e-g)*1000,age=(e-ts)*1000 if ts else -1,
                    dx=int(state[0]),dy=int(state[1]),valid=int(state[2])))
        report(mode,rows)
    src.freebuffer()
    dst.freebuffer()

def cnn():
    import cv2 as cv
    cv.setNumThreads(2)
    folder=Path('/home/xilinx/vision26')
    src,dst,run=overlay(folder/'vision.bit',124120,743424)
    src[:]=np.fromfile(folder/'input.bin','<u4')
    run()
    np.testing.assert_array_equal(np.asarray(dst),np.fromfile(folder/'reference.bin','<i4'))
    print('CNN reference matched',dst.size)
    post=ct.CDLL(str(folder/'post.so'))
    post.pack.argtypes=[ptr]*2
    post.post.argtypes=[ptr]*4
    params=np.load(folder/'params.npz')
    scale=np.ascontiguousarray(params['scale']/255,'f')
    bias=np.ascontiguousarray(params['bias'],'f')
    feat=np.empty((1,24,176,176),'f')
    for full in [False,True]:
        if full:
            net=cv.dnn.readNet(str(folder/'tail.onnx'))
        rows=[]
        for i in range(10 if full else 55):
            t=now()
            ts,s=grab()
            g=now()
            pixels=np.ctypeslib.as_array(ct.cast(raw,ct.POINTER(ct.c_uint8)),(480,640,2))
            pic=cv.resize(cv.cvtColor(pixels,cv.COLOR_YUV2BGR_YUY2),(352,352))
            pic=cv.flip(pic,-1)
            post.pack(pic.ctypes.data,src.ctypes.data+864)
            p=now()
            run()
            d=now()
            post.post(dst.ctypes.data,feat.ctypes.data,scale.ctypes.data,bias.ctypes.data)
            h=now()
            if full:
                net.setInput(feat)
                out=net.forward()
                assert np.isfinite(out).all()
            e=now()
            if i>=(2 if full else 5):
                rows.append(dict(begin=t,end=e,seq=s,wait=(g-t)*1000,pre=(p-g)*1000,
                    dma=(d-p)*1000,bridge=(h-d)*1000,tail=(e-h)*1000,
                    compute=(e-g)*1000,age=(e-ts)*1000 if ts else -1))
        report('cnn' if full else 'stem',rows)
    src.freebuffer()
    dst.freebuffer()

if __name__=='__main__':
    try:
        if lib.start():
            raise RuntimeError('camera open')
        motion()
        cnn()
    finally:
        lib.finish()
        BaseOverlay('base.bit')
        print('base restored')
