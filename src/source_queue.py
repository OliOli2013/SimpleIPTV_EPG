# -*- coding: utf-8 -*-
"""Bounded subprocess pool. An unresponsive source cannot hold a queue slot."""
import collections
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

CLOCK = getattr(time,'monotonic',time.time)
MAX_OUTPUT = 24 * 1024 * 1024
MIN_ALLOWANCE = 128 * 1024

def python_cmd():
    path=sys.executable or ''
    if re.match(r'^python3(?:\.[0-9]+)?$',os.path.basename(path)) and os.access(path,os.X_OK):
        return path
    return shutil.which('python3')

def launch(src,profiles,legacy,allow,days,now,directory,python,period,native=None):
    """Only locally generated identity metadata is passed to the subprocess."""
    unit=tempfile.mkdtemp(prefix='source-',dir=directory)
    result=os.path.join(unit,'result.json')
    spec=os.path.join(unit,'job.json')
    package=os.path.basename(os.path.dirname(__file__))
    parent=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        job={'source':src,'profiles':[[list(k),v] for k,v in profiles.items()],
             'legacy':[[list(k),v] for k,v in legacy.items() if k in profiles],
             'allowance':allow,'days':days,'now':now,'period':period}
        if native is not None:
            url,entries=native
            job['native']=[url,[[list(k),v] for k,v in entries.items()]]
        with open(spec,'w',encoding='utf-8') as f: json.dump(job,f,separators=(',',':'),ensure_ascii=False)
        command=[python,'-B','-m',package+'.source_job',spec,result]
        with open(os.devnull,'wb') as null:
            proc=subprocess.Popen(command,cwd=parent,stdin=subprocess.DEVNULL,stdout=null,stderr=null,
                                  close_fds=True)
        return unit,proc,result
    except Exception:
        shutil.rmtree(unit,ignore_errors=True)
        raise

def empty(state,size=0):
    return state,{},set(),size

def readback(job,capacity):
    try:
        if os.path.getsize(job)>MAX_OUTPUT: return empty('response_limit',capacity)
        with open(job,'r',encoding='utf-8') as f: state,found,declared,size=json.load(f)
        found={tuple(k):(rank,[tuple(row) for row in rows]) for k,rank,rows in found}
        return state,found,{tuple(k) for k in declared},min(capacity,max(0,int(size)))
    except (ValueError,TypeError,OSError):
        return empty('worker_error',capacity)

def observed_bytes(unit,capacity):
    try:
        # The HTTP worker writes the compressed body incrementally. On a
        # hard stop count its bytes plus at most one unstaged read block.
        count=sum(os.path.getsize(os.path.join(unit,n)) for n in os.listdir(unit)
                  if n.startswith('aioepg-'))
        return min(capacity,count+65536)
    except OSError:
        return capacity

def stop(proc):
    if proc.poll() is None:
        try: proc.kill()
        except OSError: pass
    try: proc.wait(timeout=1)
    except (OSError,subprocess.TimeoutExpired): pass

def fetch_all(order,requests,profiles,legacy,days,now,tmp,budget,per_file,deadline,
              progress=lambda x:None,slots=3,period=70,start=launch,native=None):
    waiting=collections.deque(order)
    running={}
    used=0
    python=python_cmd()
    if not python:
        for src in waiting: yield src,empty('no_python_runner')
        return
    os.makedirs(tmp,exist_ok=True)
    jobroot=tempfile.mkdtemp(prefix='epg-queue-',dir=tmp)
    try:
        while waiting or running:
            now_clock=CLOCK()
            for src,(unit,proc,result,cap,until) in list(running.items()):
                if proc.poll() is not None:
                    outcome=readback(result,cap) if proc.returncode==0 else empty('worker_error',cap)
                elif now_clock>=until:
                    stop(proc)
                    outcome=empty('job_deadline',observed_bytes(unit,cap))
                else:
                    continue
                del running[src]
                used+=outcome[3]
                shutil.rmtree(unit,ignore_errors=True)
                yield src,outcome
            while waiting and len(running)<slots and CLOCK()<deadline:
                reserved=sum(args[3] for args in running.values())
                remaining=budget-used-reserved
                if remaining<MIN_ALLOWANCE or (running and remaining<per_file):
                    # An in-flight job usually uses much less than its
                    # reservation. Wait for the refund, rather than launch
                    # a later feed with an artificially tiny allowance.
                    break
                src=waiting.popleft()
                cap=min(per_file,remaining)
                duration=min(period,max(1,deadline-CLOCK()))
                progress(src)
                try:
                    unit,proc,result=start(src,{k:profiles[k] for k in requests[src]},legacy,
                                           cap,days,now,jobroot,python,duration,
                                           **({'native':native[src]} if native and src in native else {}))
                except (OSError,ValueError,TypeError):
                    yield src,empty('worker_start_error')
                    continue
                running[src]=(unit,proc,result,cap,min(deadline,CLOCK()+duration))
            if waiting and not running:
                state='overall_deadline' if CLOCK()>=deadline else 'transfer_budget'
                for src in waiting: yield src,empty(state)
                break
            if running: time.sleep(0.08)
    finally:
        for _unit,proc,_result,_cap,_until in running.values(): stop(proc)
        shutil.rmtree(jobroot,ignore_errors=True)
