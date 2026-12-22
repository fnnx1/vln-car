import os, select, signal, subprocess, time

stop = b''.join(f'#{i:03}P1500T0000!'.encode() for i in range(6,10))
forward = b'#006P2500T0000!#007P0500T0000!#008P2500T0000!#009P0500T0000!'
master, slave = os.openpty()

def expect(frame):
    data = b''
    while len(data) < 60:
        assert select.select([master], [], [], 1)[0], 'serial timeout'
        data += os.read(master, 60-len(data))
    assert data == frame, data

with subprocess.Popen(['target/debug/vln-car','--port',os.ttyname(slave)],stdin=subprocess.PIPE,bufsize=0) as proc:
    assert not select.select([master], [], [], .05)[0]
    proc.stdin.write(b'w')
    assert not select.select([master], [], [], .05)[0]
    for _ in range(2):
        proc.stdin.write(b' ')
        assert not select.select([master], [], [], .05)[0]
        proc.stdin.write(b'w')
        expect(forward)
        if _ == 0:
            start = time.monotonic()
            proc.stdin.write(b'w')
            expect(stop)
            assert .45 < time.monotonic()-start < .65
        else:
            proc.send_signal(signal.SIGTERM)
            expect(stop)
    assert proc.wait(timeout=1) == 0
assert not select.select([master], [], [], .05)[0]
print('PTY OK')

with subprocess.Popen(['target/debug/vln-car','--point',os.ttyname(slave),'w']) as proc:
    expect(b'#006P1650T0000!#007P1350T0000!#008P1650T0000!#009P1350T0000!')
    start=time.monotonic()
    expect(stop)
    assert .07<time.monotonic()-start<.20
    assert proc.wait(timeout=1)==0
assert not select.select([master],[],[],.05)[0]
print('Point pulse OK')

def smooth_frame(delta):
    return ''.join(f'#{i:03}P{1500+(1 if i%2==0 else -1)*delta:04}T0000!' for i in range(6,10)).encode()

for timeout in [False,True]:
    with subprocess.Popen(['target/debug/vln-car','--smooth',os.ttyname(slave)],
                          stdin=subprocess.PIPE,bufsize=0) as proc:
        proc.stdin.write(b'w')
        start=time.monotonic()
        for delta in range(3,61,3):
            if delta%12==0:
                proc.stdin.write(b'w')
            expect(smooth_frame(delta))
        assert .55 < time.monotonic()-start < .95
        proc.stdin.write(b'W')
        for delta in [53,46,42]:
            expect(smooth_frame(delta))
        if not timeout:
            proc.stdin.close()
        expect(stop)
        assert proc.wait(timeout=1)==0
print('Smooth ramp, slowdown, pipe close, timeout OK')

for cmd,sign in [(b'l',-1),(b'r',1)]:
    with subprocess.Popen(['target/debug/vln-car','--smooth',os.ttyname(slave)],
                          stdin=subprocess.PIPE,bufsize=0) as proc:
        for delta in [*range(3,40,3),40]:
            if delta in (3,15,27,39):proc.stdin.write(cmd)
            expect(''.join(f'#{i:03}P{1500+sign*delta:04}T0000!' for i in range(6,10)).encode())
        if cmd==b'l':
            proc.stdin.close()
        else:
            start=time.monotonic()
        expect(stop)
        if cmd==b'r': assert .12<time.monotonic()-start<.35
        assert proc.wait(timeout=1)==0
print('Candidate yaw frames, pipe close and timeout OK')

for cmd in (b'a',b'A',b'd',b'D',b'dr'):
    with subprocess.Popen(['target/debug/vln-car','--smooth',os.ttyname(slave)],
                          stdin=subprocess.PIPE,bufsize=0) as proc:
        proc.stdin.write(cmd)
        assert proc.wait(timeout=1)==0
    assert not select.select([master],[],[],.02)[0]
for cmd in ('a','d'):
    result=subprocess.run(['target/debug/vln-car','--point',os.ttyname(slave),cmd],capture_output=True)
    assert result.returncode and b'invalid point motion' in result.stderr
    assert not select.select([master],[],[],.02)[0]
print('Unverified point strafe rejected without motion OK')
