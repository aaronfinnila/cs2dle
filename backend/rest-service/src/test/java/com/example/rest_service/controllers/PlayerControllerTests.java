package com.example.rest_service.controllers;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.util.List;

import org.junit.jupiter.api.Test;

import com.example.rest_service.dtos.PlayerDto;
import com.example.rest_service.entities.Player;
import com.example.rest_service.mappers.PlayerMapper;
import com.example.rest_service.repositories.PlayerRepository;

class PlayerControllerTests {

    @Test
    void getAllPlayersUsesEligiblePlayersOnly() {
        PlayerRepository repository = mock(PlayerRepository.class);
        PlayerMapper mapper = mock(PlayerMapper.class);
        Player player = new Player();
        player.setEligible(true);
        PlayerDto dto = new PlayerDto();
        when(repository.findByEligibleTrue()).thenReturn(List.of(player));
        when(mapper.toDto(player)).thenReturn(dto);

        PlayerController controller = new PlayerController(repository, mapper);

        assertEquals(List.of(dto), controller.getAllPlayers());
        verify(repository).findByEligibleTrue();
        verify(repository, never()).findAll();
    }

    @Test
    void getAllPlayersDoesNotFallBackToIneligiblePlayers() {
        PlayerRepository repository = mock(PlayerRepository.class);
        PlayerMapper mapper = mock(PlayerMapper.class);
        when(repository.findByEligibleTrue()).thenReturn(List.of());

        PlayerController controller = new PlayerController(repository, mapper);

        assertEquals(List.of(), controller.getAllPlayers());
        verify(repository, never()).findAll();
    }
}
