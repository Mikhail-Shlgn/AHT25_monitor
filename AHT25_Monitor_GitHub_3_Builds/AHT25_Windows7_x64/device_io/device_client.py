from abc import ABC, abstractmethod

class DeviceClient(ABC):
    @abstractmethod
    def start(self): ...
    @abstractmethod
    def stop(self): ...
