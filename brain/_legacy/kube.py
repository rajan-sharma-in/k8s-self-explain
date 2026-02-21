from __future__ import annotations

from kubernetes import client, config


def load_config():
    try:
        config.load_incluster_config()
    except config.ConfigException:
        config.load_kube_config()


def get_clients():
    load_config()
    return (
        client.CoreV1Api(),
        client.AppsV1Api(),
        client.NetworkingV1Api(),
        client.BatchV1Api(),
    )
