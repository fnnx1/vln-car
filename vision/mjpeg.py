"""Measure MJPEG motion, optionally feeding dummy frame-sized bursts to an SSH pipe."""
import os
from bench import (lib, now, grab, overlay, report, BaseOverlay, np, ct, ptr)

lib.small_gray.argtypes=[ptr]
lib.payload.restype=ct.c_uint
def test():
    src,dst,run=overlay('vision.bit',19200,8112)
    a=np.zeros((120,160),np.uint8)
    b=np.empty_like(a)
    state=np.zeros(3,np.int32)
    if lib.start_mode(1):
        raise RuntimeError("MJPEG 640x480 unavailable")
    print('MJPEG 640x480')
    dummy=bytes(1024*1024)
    out=os.open('sink',os.O_NONBLOCK|os.O_WRONLY) if os.getenv('LOAD') else None
    for rate in ([0,2,10] if out is not None else [0]):
        rows=[]
        due=0
        pending=memoryview(b'')
        sent=lost=0
        for i in range(170):
            t=now()
            ts,s=grab()
            g=now()
            size=lib.payload()
            if lib.small_gray(b.ctypes.data):
                raise RuntimeError("JPEG decode failed")
            h=now()
            lib.pack_tiles(a.ctypes.data,b.ctypes.data,src.ctypes.data)
            p=now()
            run()
            d=now()
            lib.estimate(dst.ctypes.data,state.ctypes.data)
            e=now()
            if i==12:
                ref=np.empty_like(np.asarray(dst))
                lib.reference(src.ctypes.data,ref.ctypes.data)
                np.testing.assert_array_equal(np.asarray(dst),ref)
                print('MJPEG costs matched',dst.size,'Y std',float(b.std()))
            if i>=20:
                rows.append(dict(begin=t,end=e,seq=s,bytes=size,wait=(g-t)*1000,
                    gray=(h-g)*1000,pack=(p-h)*1000,match=(d-p)*1000,
                    reduce=(e-d)*1000,compute=(e-g)*1000,age=(e-ts)*1000 if ts else -1,
                    dx=int(state[0]),dy=int(state[1]),valid=int(state[2])))
                if rate:
                    if not due: due=e
                    if e>=due:
                        due+=1/rate
                        if pending: lost+=1
                        else: pending=memoryview(dummy)[:size]
                    if pending:
                        try:
                            count=os.write(out,pending)
                            pending=pending[count:]
                            sent+=count
                        except BlockingIOError:
                            pass
            a,b=b,a
        report('mjpeg'+str(rate),rows)
        elapsed=rows[-1]['end']-rows[0]['begin']
        print('observed camera payload Mbps',sum(r['bytes'] for r in rows)*8e-6/elapsed,
              'dummy queued Mbps',sent*8e-6/elapsed,'queue drops',lost,'remaining',len(pending))
    if out is not None:
        os.close(out)
    src.freebuffer()
    dst.freebuffer()

if __name__=='__main__':
    try:
        test()
    finally:
        lib.finish()
        BaseOverlay('base.bit')
        print('base restored')
