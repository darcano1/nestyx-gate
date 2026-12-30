"""A resolver that knows one name. Runs inside a lab site."""

import socket
import sys

import dns.message
import dns.rdatatype
import dns.rrset

ADDRESS = sys.argv[1]
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    sock.bind((ADDRESS, 53))
    while True:
        data, peer = sock.recvfrom(4096)
        query = dns.message.from_wire(data)
        reply = dns.message.make_response(query)
        question = query.question[0]
        if question.name.to_text() == "app.internal." and question.rdtype == dns.rdatatype.A:
            reply.answer.append(dns.rrset.from_text(question.name, 30, "IN", "A", ADDRESS))
        sock.sendto(reply.to_wire(), peer)
