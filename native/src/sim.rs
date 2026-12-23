// Desktop camera adapter. The planner receives JPEGs, never simulator poses.
use super::*;
use base64::{engine::general_purpose::STANDARD, Engine};
use std::io::BufRead;

pub fn run() {
    let port = std::env::args().nth(2).unwrap();
    assert!(port.starts_with("/dev/pts/") && port[9..].parse::<u32>().is_ok());
    let shared = Arc::new(Mutex::new(State {
        port,
        msg: "Simulation idle".into(),
        ..State::default()
    }));
    for (i, line) in io::stdin().lock().lines().enumerate() {
        let ts = now();
        let data: Value = serde_json::from_str(&line.unwrap()).unwrap();
        let jpg = STANDARD.decode(data["jpg"].as_str().unwrap()).unwrap();
        let seq = i as u32 + 1;
        let frame = Frame {
            ts,
            seq,
            gray: vision::image(&jpg),
            jpg,
        };
        let cmd = &data["cmd"];
        let error = {
            let mut s = shared.lock().unwrap();
            s.check(now());
            if cmd.is_null() {
                None
            } else {
                s.command(cmd).err()
            }
        };
        update(&shared, Arc::new(frame), 1);
        let s = shared.lock().unwrap();
        println!(
            "{}",
            json!({
                "seq":seq,"id":s.id,"valid":s.valid,"msg":s.msg,"error":error,
                "ground_flow":s.flow.as_ref().map(flow::Flow::summary),
                "steps":s.steps,"turn":s.turn.map(char::from),"xy":s.goal,
                "dot":s.goal.map(vision::pixel),"active":s.motor.is_some()
            })
        );
    }
    shared.lock().unwrap().stop("Simulator closed");
}
